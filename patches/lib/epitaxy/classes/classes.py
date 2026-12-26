"""12 里一个 kext 的类清单（自动推出，不用手写 spec）。

每个类：元类对象、类名、实例大小、父元类、init 函数、元类虚表、类虚表。
- 元类对象/名/大小/父：family.metaclasses12（扫 OSMetaClass 构造调用点 `bl CTOR12` 前面的参数）。
- init 函数：包含这个调用点的函数（vslots.function_starts）。
- 元类虚表：init 函数里 `adrp; add; add #0x10; str x8,[x0]` 取到的虚表（OSMetaClass 子类，槽数 13，覆盖 alloc）。
- 类虚表：元类虚表槽 12（alloc）→ 它（及其一两层 bl 的 ctor）里 `adrp; add; add #0x10` 取到的、槽数 > 13 的虚表。
- 父类：父元类对象落在本 kext 的元类里 → {"of": 下标}；否则按父类名给内核/别的 kext 的类（引擎再解析 12/13 虚表）。
"""
import copy
import struct

import numpy as np

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes import data
from patches.lib.epitaxy.classes.calls import branch_sites
from patches.lib.epitaxy.classes.classsizes import with_movk
from patches.lib.epitaxy.classes.family import metaclasses12
from patches.lib.epitaxy.classes.images import per_kernel
from patches.lib.epitaxy.classes.vslots import function_starts
from patches.lib.kernel.merged_kc import va_of

PORT = port.current()

ALLOC_SLOT = 12                       # OSMetaClass 虚表里 alloc() 的槽下标（12 的 OSMetaClass 13 槽，alloc 是最后一个）
WINDOW = 0x180                        # alloc/ctor 往后看的字节数


def vtable_refs(image, start, size):
    """[start, start+size) 这段代码里 `adrp; add; add #0x10` 取到的虚表起点（顺序）。"""
    raw = image.kernel.read(start, size)
    return [v for v, _ in _vtable_ref_sites(np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4"), start)]


def _vtable_ref_sites(w, start):
    """[(虚表起点, adrp 是第几条指令)]"""
    out = []
    for i in map(int, np.nonzero((w[:-2] & 0x9f000000) == 0x90000000)[0]):
        first, second, third = int(w[i]), int(w[i + 1]), int(w[i + 2])
        if (second & 0xff800000) != 0x91000000 or (third & 0xff800000) != 0x91000000 or (third >> 10) & 0xfff != 0x10:
            continue
        register = first & 31
        if (second >> 5) & 31 != register or (third >> 5) & 31 != (second & 31):
            continue
        imm = ((first >> 29) & 3) | (((first >> 5) & 0x7ffff) << 2)
        if imm & 0x100000:
            imm -= 0x200000
        out.append(((((start + i * 4) & ~0xfff) + (imm << 12)) + ((second >> 10) & 0xfff), i))
    return out


def vtable_stores(image, start, size):
    """同 vtable_refs，另给出虚表指针写到对象的哪个偏移（紧跟着的 `str xV,[xN,#off]`；看不出来为 None）。"""
    out = []
    w = np.frombuffer(image.kernel.read(start, size // 4 * 4), dtype="<u4")
    for v, i in _vtable_ref_sites(w, start):
        out.append((v, _store_offset(w, i)))
    return out


def _store_offset(w, i, last=2):
    """第 i 条起取到的虚表指针（12：`adrp; add; add #0x10`，last=2；13：`adrp; add`，last=1）随后写到对象的哪个偏移；看不出来为 None。"""
    reg = int(w[i + last]) & 31
    for word in map(int, w[i + last + 1:i + last + 9]):
        if (word & 0xffc00000) == 0xf9000000 and word & 31 == reg:
            return ((word >> 10) & 0xfff) * 8
    return None


def _first_bl_targets(image, start, size, limit=6):
    raw = image.kernel.read(start, size)
    return [t for _, t, kind in branch_sites(raw, start) if kind in ("bl", "b")][:limit]


def class_vtable_of(image, meta_vtable, known, starts=None):
    """从元类虚表的 alloc 槽找类虚表起点（构造函数最后写入的那个）；known = 已知虚表起点 → 槽数。找不到返回 None。
    starts：函数起点排序列表，用来把窗口截在函数内；alloc → ctor → 基类 ctor 最多三层。"""
    import bisect
    alloc = data.slot_targets(image.kernel, meta_vtable, ALLOC_SLOT + 1)[ALLOC_SLOT]

    def window(f):
        if starts:
            i = bisect.bisect_right(starts, f)
            if i < len(starts):
                return min(WINDOW, starts[i] - f)
        return WINDOW
    seen, queue = set(), [alloc]
    for _ in range(3):
        nxt = []
        for f in queue:
            if f in seen:
                continue
            seen.add(f)
            n = window(f)
            if n < 8:
                continue
            found = [(v, o) for v, o in vtable_stores(image, f, n) if known.get(v, 0) > 13]
            if found:
                # 类虚表写在 this+0；写到别的偏移的是内嵌成员的（AGXGLContext 构造函数最后写的是 +0x13a0 成员的虚表）
                return next((v for v, o in reversed(found) if o == 0), found[-1][0])
            nxt += _first_bl_targets(image, f, n)
        queue = nxt
    return None


def ctor_sequence(image, meta_vtable, known, starts, stub_lo, stub_hi):
    """alloc → ctor 链上按执行顺序写入的类虚表（只留 known 里的，去重保序）：[最老祖先, …, 本类]。"""
    import bisect
    alloc = data.slot_targets(image.kernel, meta_vtable, ALLOC_SLOT + 1)[ALLOC_SLOT]
    seq, seen = [], set()

    def window(f):
        i = bisect.bisect_right(starts, f)
        return min(WINDOW, (starts[i] - f) if i < len(starts) else WINDOW)

    def walk(f, depth):
        if depth == 0 or f in seen or not stub_lo <= f < stub_hi:
            return
        seen.add(f)
        n = window(f)
        if n < 8:
            return
        raw = image.kernel.read(f, n)
        w = np.frombuffer(raw[:n // 4 * 4], dtype="<u4")
        events = []
        for i in range(len(w) - 2):
            x, y, z = int(w[i]), int(w[i + 1]), int(w[i + 2])
            if (x & 0x9f000000) == 0x90000000 and (y & 0xff800000) == 0x91000000 and (z & 0xff800000) == 0x91000000 \
                    and (z >> 10) & 0xfff == 0x10 and ((y >> 5) & 31) == (x & 31):
                imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
                if imm & 0x100000:
                    imm -= 0x200000
                v = (((f + i * 4) & ~0xfff) + (imm << 12)) + ((y >> 10) & 0xfff)
                if known.get(v, 0) > 13 and not _store_offset(w, i):        # 写到 this+非 0 的是内嵌成员的虚表，不在继承链上
                    events.append((i, "v", v))
            if (x & 0xfc000000) == 0x94000000:
                off = x & 0x3ffffff
                if off & 0x2000000:
                    off -= 0x4000000
                events.append((i, "c", f + i * 4 + off * 4))
        for _, kind, value in sorted(events):
            if kind == "c":
                walk(value, depth - 1)
            elif value not in seq:
                seq.append(value)
    walk(alloc, 3)
    return seq


@per_kernel(copy.deepcopy)
def classes(k12, bundle):
    """[dict(name, size, meta, super, init, meta_vtable, vtable, slots, meta_slots, base)] 按 init 函数地址（代码顺序）排列。
    base: {"of": 下标} 或 {"name": 父类名, "meta": 父元类地址}（内核/其它 kext 的类）。
    抽象类没有 alloc，类虚表由"本 kext 里没被具体类认领的虚表"按继承关系补（无法唯一确定的留 None）。"""
    stub = k12.stub(bundle)
    metas = {a: m for a, m in metaclasses12(k12).items() if stub.code <= m["site"] < stub.end}
    vts = data.vtables(k12.kc, stub, k12.kernel)
    starts = sorted(function_starts(k12, bundle))
    out = []
    for address, m in sorted(metas.items(), key=lambda kv: kv[1]["site"]):
        init = max(s for s in starts if s <= m["site"])
        metavt = next((v for v in vtable_refs(k12, m["site"], 0x60) if vts.get(v) == 13), None)       # 构造调用之后紧跟着写元类虚表
        vt = class_vtable_of(k12, metavt, vts, starts) if metavt else None
        out.append(dict(name=m["name"], size=m["size"], meta=address, super=m["super"], init=init, meta_vtable=metavt,
                        vtable=vt, slots=vts.get(vt), meta_slots=vts.get(metavt)))
    by_meta = {c["meta"]: i for i, c in enumerate(out)}
    all_meta = metaclasses12(k12)
    for c in out:
        if c["super"] in by_meta:
            c["base"] = {"of": by_meta[c["super"]]}
        else:
            sup = all_meta.get(c["super"])
            c["base"] = {"name": sup["name"] if sup else PORT.KNOWN_META.get(c["super"]), "meta": c["super"]}
    # 抽象祖先：沿具体子类的构造序列往前认
    for c in out:
        if c["vtable"] is None or c["meta_vtable"] is None:
            continue
        seq = ctor_sequence(k12, c["meta_vtable"], vts, starts, stub.code, stub.end)
        if not seq or seq[-1] != c["vtable"]:
            continue
        chain, cur = [], c
        while "of" in cur["base"]:
            cur = out[cur["base"]["of"]]
            chain.append(cur)
        for depth, anc in enumerate(chain, 1):
            if anc["vtable"] is None and len(seq) > depth:
                anc["vtable"], anc["slots"] = seq[-1 - depth], vts[seq[-1 - depth]]
    # 抽象类：未被认领的类虚表（槽数 > 13，不是任何元类虚表）按"每个抽象类一个"配对，只在恰好一一对应时才补
    claimed = {c["vtable"] for c in out if c["vtable"]}
    meta_vts = {c["meta_vtable"] for c in out}
    stores = {}
    for v, off in vtable_stores(k12, stub.code, stub.end - stub.code):
        stores.setdefault(v, set()).add(off)
    embedded = {v for v, offs in stores.items() if None not in offs and 0 not in offs}      # 只写到过 this+非 0：内嵌成员的虚表
    free = sorted(v for v, n in vts.items() if n > 13 and v not in claimed and v not in meta_vts and v not in embedded)
    abstract = [c for c in out if c["vtable"] is None]
    if len(free) == len(abstract) == 1:
        abstract[0]["vtable"], abstract[0]["slots"] = free[0], vts[free[0]]
    elif abstract:
        for c in abstract:
            c["unassigned_candidates"] = free
    return out


# ---- 13 一侧：同样的类清单（名字 → 元类/父/大小/类虚表），用来给"基类在共有 kext 里"解 13 虚表

def _regs13(k13, w, base, index, window=14):
    """bl 前 window 条指令里 x0/x1/x2/w3 的值：adrp+add 直接地址；mov w3；mov 寄存器；不处理 got。"""
    regs, size = {}, None
    for k in range(max(0, index - window), index):
        x = int(w[k])
        if x == 0xd65f03c0 or (x & 0xfc000000) == 0x14000000:                    # 前一个函数到此为止
            regs, size = {}, None
        elif (x & 0xffe0001f) == 0x52800003:                                     # mov w3,#imm16
            size = with_movk((x >> 5) & 0xffff, 3, w[k + 1:index])
        elif (x & 0x9f000000) == 0x90000000:
            imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
            if imm & 0x100000:
                imm -= 0x200000
            regs[x & 31] = ((base + k * 4) & ~0xfff) + (imm << 12)
        elif (x & 0xffc00000) == 0x91000000 and ((x >> 5) & 31) in regs and (x & 31) == ((x >> 5) & 31):
            regs[x & 31] = regs[(x >> 5) & 31] + ((x >> 10) & 0xfff)
        elif (x & 0xffe0ffe0) == 0xaa0003e0:                                     # mov xd, xm
            regs.pop(x & 31, None)
            if (x >> 16) & 31 in regs:
                regs[x & 31] = regs[(x >> 16) & 31]
        elif (x & 0xfc000000) == 0x94000000:                                     # 调用冲掉参数寄存器
            regs = {r: v for r, v in regs.items() if r > 18}
    return regs, size


def _seq13(k13, start, known, depth=3, seen=None):
    """从 alloc 起，按执行顺序写入的类虚表（slot0 地址，限 known 里的），callee 先于 caller。第一个 ret 为函数结尾。"""
    seen = seen if seen is not None else set()
    if depth == 0 or start in seen:
        return []
    seen.add(start)
    raw = k13.kernel.read(start, WINDOW)
    w = np.frombuffer(raw, dtype="<u4")
    end = len(w)
    for i in range(len(w)):
        if int(w[i]) == 0xd65f03c0:
            end = i + 1
            break
    out = []
    for i in range(end - 1):
        x, y = int(w[i]), int(w[i + 1])
        if (x & 0x9f000000) == 0x90000000 and (y & 0xffc00000) == 0x91000000 and ((y >> 5) & 31) == (x & 31):
            imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
            if imm & 0x100000:
                imm -= 0x200000
            t = (((start + i * 4) & ~0xfff) + (imm << 12)) + ((y >> 10) & 0xfff)
            if known.get(t, 0) > 14 and t not in out and not _store_offset(w, i, 1):
                out.append(t)
        if (x & 0xfc000000) == 0x94000000:
            off = x & 0x3ffffff
            if off & 0x2000000:
                off -= 0x4000000
            for t in _seq13(k13, start + i * 4 + off * 4, known, depth - 1, seen):
                if t not in out:
                    out.append(t)
    return out


@per_kernel(copy.deepcopy)
def classes13(k13, bundle):
    """13 里 bundle 的类：{名: dict(meta, super, size, metavt, vtable, slots)}（vtable/metavt 为 slot0 地址）。"""
    from patches.lib.epitaxy.classes.classsizes import _cstring
    from patches.lib.epitaxy.classes.vharvest import vtables13
    chunks = k13.code(bundle)
    known = vtables13(k13, bundle)
    out = {}
    for base, raw in chunks:
        w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
        for site, target, kind in branch_sites(raw, base):
            real = k13.stub_target(target, chunks)
            if kind != "bl" or (real if real is not None else target) not in np.atleast_1d(PORT.CTOR13):
                continue
            index = (site - base) // 4
            regs, size = _regs13(k13, w, base, index)
            if 0 not in regs or 1 not in regs or not size:
                continue
            name = _cstring(k13, regs[1])
            metavt = None
            after = regs_after = None
            # 构造调用之后紧跟 adrp x8; add x8; str x8,[x0]：元类虚表 slot0
            for k in range(index + 1, min(index + 6, len(w) - 1)):
                x, y = int(w[k]), int(w[k + 1])
                if (x & 0x9f000000) == 0x90000000 and (y & 0xffc00000) == 0x91000000 and ((y >> 5) & 31) == (x & 31):
                    imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
                    if imm & 0x100000:
                        imm -= 0x200000
                    metavt = (((base + k * 4) & ~0xfff) + (imm << 12)) + ((y >> 10) & 0xfff)
                    break
            entry = dict(meta=regs[0], super=regs.get(2), size=size, metavt=metavt, vtable=None, slots=None, seq=[])
            if metavt:
                try:
                    alloc = va_of(struct.unpack("<Q", k13.kernel.read(metavt + 8 * (ALLOC_SLOT + 1), 8))[0])
                    entry["seq"] = _seq13(k13, alloc, known)
                    if entry["seq"]:
                        entry["vtable"] = entry["seq"][-1]
                        entry["slots"] = known[entry["vtable"]]
                except ValueError:
                    pass
            out[name] = entry
    # 抽象类（alloc 返回 NULL）：沿具体子类的构造序列往前认
    by_meta = {e["meta"]: n for n, e in out.items()}
    for name, e in out.items():
        if e["vtable"] is None:
            continue
        chain, cur = [], e
        while cur["super"] in by_meta and len(chain) < 8:
            cur = out[by_meta[cur["super"]]]
            chain.append(cur)
        for depth, anc in enumerate(chain, 1):
            if anc["vtable"] is None and len(e["seq"]) > depth:
                anc["vtable"] = e["seq"][-1 - depth]
                anc["slots"] = known[anc["vtable"]]
    return out
