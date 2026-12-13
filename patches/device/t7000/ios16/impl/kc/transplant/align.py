"""跨版本同名 kext 的函数级对齐：resolver 判 ambiguous/none 的外部地址按"函数在 kext 里的序列位置"定位。

两边同名 kext 的 __TEXT_EXEC 按函数边界（transplant.apply.split_points）切开，每个函数遮掉 pc 相对字段、
adrp 页、add/ldr/str 的页内偏移后取指纹，再按指纹序列做最长公共子序列对齐。只采用"指纹相等"的配对，
地址在函数内的按同偏移映射（函数长度相同才成立）。同一指纹在两边各出现多次时由序列上下文决定，
这正是 resolver 单看函数本身判 ambiguous 的情形。
"""
import difflib
import hashlib

import numpy as np

from .apply import split_points
from .core import KC, Resolver, imports


def _mask(words):
    w = words.copy()
    w[(w & 0x7c000000) == 0x14000000] &= 0xfc000000                       # b / bl
    w[(w & 0x9f000000) == 0x90000000] &= 0x9f00001f                       # adrp
    w[(w & 0x9f000000) == 0x10000000] &= 0x9f00001f                       # adr
    cond = ((w & 0xff000010) == 0x54000000) | ((w & 0x7e000000) == 0x34000000) | ((w & 0x7e000000) == 0x36000000)
    w[cond] &= 0xff00001f
    w[(w & 0x3b000000) == 0x18000000] &= 0xff00001f                       # ldr literal
    w[(w & 0xffc00000) == 0x91000000] &= 0xffc003ff                       # add imm（adrp 配对的页内偏移）
    w[(w & 0x3b000000) == 0x39000000] &= 0xffc003ff                       # ldr/str imm（同上，也会遮掉字段偏移）
    return w


def _functions(kc, owner):
    """所有代码段（含 transplant 切出的额外段，按地址序）里的函数。"""
    out = []
    for seg in sorted((s for s in kc.k.ksegments(owner) if s["prot"] & 4 and s["name"] != "__TEXT" and s["vs"]),
                      key=lambda s: s["vm"]):
        words = np.frombuffer(kc.k.read(seg["vm"], seg["vs"] & ~3), dtype="<u4")
        bounds = [0] + split_points(words) + [len(words)]
        masked = _mask(words)
        for a, b in zip(bounds, bounds[1:]):
            out.append((seg["vm"] + 4 * a, 4 * (b - a), hashlib.sha1(masked[a:b].tobytes()).hexdigest()))
    return out


def _mnemonics(kc, start, size):
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.skipdata = True
    return [i.mnemonic for i in md.disasm(kc.k.read(start, size), start)]


def function_map(donor, target, owner, min_ratio=0.85):
    """[(donor_start, size, target_start, how)]：指纹序列对齐后相等的函数（how='same'）；
    指纹不同但处在两边函数个数相同的差异区里、施主助记符按序被目标覆盖 >= min_ratio 的按位置配对（how='similar'，
    只给函数入口，函数内地址不映射）。"""
    d, t = _functions(donor, owner), _functions(target, owner)
    sm = difflib.SequenceMatcher(None, [x[2] for x in d], [x[2] for x in t], autojunk=False)
    pairs = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            pairs += [(d[i][0], d[i][1], t[j][0], "same") for i, j in zip(range(i1, i2), range(j1, j2))]
        elif op == "replace" and i2 - i1 == j2 - j1:
            for i, j in zip(range(i1, i2), range(j1, j2)):
                a = _mnemonics(donor, d[i][0], d[i][1])
                m = difflib.SequenceMatcher(None, a, _mnemonics(target, t[j][0], t[j][1]), autojunk=False)
                covered = sum(b.size for b in m.get_matching_blocks()) / max(len(a), 1)
                if covered >= min_ratio:            # 施主指令按序几乎都在目标里（目标可多出 kdebug 等）
                    pairs.append((d[i][0], d[i][1], t[j][0], "similar"))
    return pairs


CONFLICTS = []   # (施主, 函数对齐给的, 同槽给的)


def _classes(kc, owner):
    # 缓存挂在 KC 对象上：按 id() 做全局键会在对象回收后被新 KC 复用，拿到别的内核的类表
    cache = kc.__dict__.setdefault("_align_classes", {})
    if owner not in cache:
        from patches.device.t7000.impl.kc.j96 import audio_support
        saved = audio_support.NATIVE_BUNDLE
        audio_support.NATIVE_BUNDLE = owner
        try:
            rows = audio_support.classes(kc.k, kc.k.symbols(), bundles=(owner,))
        finally:
            audio_support.NATIVE_BUNDLE = saved
        cache[owner] = [r for r in rows if r["bundle"] == owner and r.get("vtable")]
    return cache[owner]


def _slot_map(donor, target, owner):
    """同名类同槽号：施主某函数出现在哪些 (类, 槽) 上，目标同名类同槽只指向一个函数时采用。
    只用于两边槽布局在该槽之前一致的父类（15→16 核对过的：只在末尾追加或完全相同）。"""
    theirs = {r["name"]: r["slots"] for r in _classes(target, owner)}
    rows = _classes(donor, owner)
    meta = {r["metaclass"]: r for r in rows}

    def depth(r):
        n = 0
        while r["parent_meta"] in meta:
            r = meta[r["parent_meta"]]
            n += 1
        return n
    votes = {}
    for r in rows:
        t = theirs.get(r["name"])
        if not t:
            continue
        for n, f in enumerate(r["slots"]):
            if n < len(t):
                votes.setdefault(f, []).append((depth(r), t[n]))
    # 同一施主函数出现在父子类的同一槽：以最靠根的类（函数的定义处）为准——子类在 16 里可能新覆写了它
    out = {}
    for f, v in votes.items():
        top = min(d for d, _ in v)
        picks = {x for d, x in v if d == top}
        if len(picks) == 1:
            out[f] = picks.pop()
    return out


def auto_overrides(donor, target, bundle, skip=()):
    """resolver 解不出（ambiguous / none）的代码地址，按 function_map 补。返回 {donor: target} 与未解出的列表。"""
    ext, _ = imports(donor, bundle)
    resolver = Resolver(donor, target)
    maps, out, left = {}, {}, []
    for va in sorted(ext):
        if va in skip:
            continue
        r = resolver.resolve(va)
        if r["target"] is not None and r["method"] not in ("none", "ambiguous"):
            continue
        owner = r.get("owner")
        if not owner or owner == "kernel" or owner not in target.k.kexts:
            left.append((va, r["method"], owner))
            continue
        if not r.get("code"):
            key = ("vt", owner)
            if key not in maps:
                theirs = {r["name"]: r for r in _classes(target, owner)}
                maps[key] = [(r["vtable"], len(r["slots"]), theirs[r["name"]]["vtable"])
                             for r in _classes(donor, owner) if r["name"] in theirs]
            # vtable 头及其前 0x40 字节内（adrp+add 先算到这里、再带偏移访问 vtable）：按同名类 vtable 相对映射
            hit = next((t + va - d for d, n, t in maps[key] if d - 0x40 <= va < d + 8 * n), None)
            if hit is None:
                left.append((va, r["method"], owner))
            else:
                out[va] = hit
            continue
        if owner not in maps:
            maps[owner] = function_map(donor, target, owner)
        key = ("slots", owner)
        if key not in maps:
            maps[key] = _slot_map(donor, target, owner)
        hit = next((p for p in maps[owner] if p[0] <= va < p[0] + p[1] and (p[3] == "same" or va == p[0])), None)
        by_slot = maps[key].get(va)
        if hit is not None and (by_slot is None or by_slot == hit[2] + va - hit[0]):
            out[va] = hit[2] + va - hit[0]
        elif by_slot is not None:
            # 两者不一致时取同类同槽：只有一条指令的空函数（ret 等）序列对齐会错位
            out[va] = by_slot
            if hit is not None:
                CONFLICTS.append((va, hit[2] + va - hit[0], by_slot))
        else:
            left.append((va, r["method"], owner))
    return out, left
