"""虚函数的 12→13 对应：在两边都有的 kext 里，把同一个类的 12 虚表与 13 虚表按槽对齐。

pairs.json（harvest）只含被 bl 调用过的函数；虚函数多半只经虚表调用，要另收。
1. 12 虚表：代码里 adrp; add; add #0x10（data.vtables）。13 虚表：adrp; add 直接取槽 0，前 16 字节是 0,0。
2. 同一 kext 里 12 虚表与 13 虚表配对：槽函数指纹的交集最大者（交集 ≥ 30% 才配）。
3. 槽函数指纹序列对齐（difflib）；指纹相同的槽直接配对，等长的替换区间逐槽配对，骨架相似度 ≥ 0.5 才收。
结果合并进 pairs.json，来源记 "vt"。
"""
import json
import struct
from pathlib import Path

import numpy as np

from patches.lib.epitaxy.classes import data
from patches.lib.epitaxy.classes.calls import fingerprint
from patches.lib.epitaxy.classes.harvest import OUT, similarity
from patches.lib.epitaxy.classes.images import K12, K13, per_kernel
from patches.lib.epitaxy.native import SequenceMatcher


@per_kernel()
def vtables13(k13, bundle):
    """13 kext 代码里 adrp+add 指向的、头是 0,0 的虚表：{槽 0 地址: 槽数}。"""
    out = {}
    for base, raw in k13.code(bundle):
        w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
        for i in np.nonzero(((w[:-1] & 0x9f000000) == 0x90000000) & ((w[1:] & 0xff800000) == 0x91000000) & ((w[1:] >> 5) & 31 == w[:-1] & 31))[0].tolist():
            first, second = int(w[i]), int(w[i + 1])
            if (second & 0xff800000) != 0x91000000 or (second >> 5) & 31 != first & 31:
                continue
            imm = ((first >> 29) & 3) | (((first >> 5) & 0x7ffff) << 2)
            if imm & 0x100000:
                imm -= 0x200000
            target = ((base + i * 4) & ~0xfff) + (imm << 12) + ((second >> 10) & 0xfff)
            for start in (target - 16, target):                 # 单 add 取槽 0；两 add 的第一个取头
                try:
                    if struct.unpack("<QQ", k13.kernel.read(start, 16)) != (0, 0):
                        continue
                    n = 0
                    while n < 1024:
                        a, b = struct.unpack("<QQ", k13.kernel.read(start + 16 + n * 8, 16))
                        if (a, b) == (0, 0) or a < 0xfffffff000000000:
                            break
                        n += 1
                except ValueError:
                    continue
                if n:
                    out[start + 16] = n
    return out


def _slots13(k13, start, n):
    return list(struct.unpack(f"<{n}Q", k13.kernel.read(start, n * 8)))


@per_kernel(None)
def _shared(image):
    """这个内核里已经算过的函数指纹。"""
    return {}


class FP:
    def __init__(self, image):
        self.image, self.cache = image, _shared(image)

    def __call__(self, address):
        if address not in self.cache:
            try:
                self.cache[address] = fingerprint(self.image.kernel.read(address, 2048), 0)
            except ValueError:
                self.cache[address] = None
        return self.cache[address]


def collect(k12, k13, only=None, starts=False):
    """[(bundle, slots12, slots13)]：同 kext、配上的虚表对；only 给定时只处理这些 bundle。"""
    fp12, fp13 = FP(k12), FP(k13)
    out = []
    for bundle in (only or k12.kexts):
        if bundle not in k13.kexts or not k12.code(bundle) or not k13.code(bundle):
            continue
        v12 = {s: data.slot_targets(k12.kernel, s, n) for s, n in data.vtables(k12.kc, k12.stub(bundle), k12.kernel).items()}
        v13 = {s: _slots13(k13, s, n) for s, n in vtables13(k13, bundle).items()}
        fps13 = {s: {fp13(x) for x in slots} - {None} for s, slots in v13.items()}
        for s12, slots12 in v12.items():
            mine = {fp12(x) for x in slots12} - {None}
            best = max(v13, key=lambda s: len(mine & fps13[s]) if abs(len(v13[s]) - len(slots12)) <= 12 else -1, default=None)
            if best is not None and len(mine) and len(mine & fps13[best]) >= 0.3 * len(mine):
                out.append((bundle, slots12, v13[best], s12, best) if starts else (bundle, slots12, v13[best]))
    return out


def harvest(k12, k13, tables):
    fp12, fp13 = FP(k12), FP(k13)
    pairs, votes = {}, {}
    for _, slots12, slots13 in tables:
        t12 = [fp12(x) or ("?", x) for x in slots12]
        t13 = [fp13(x) or ("?", x) for x in slots13]
        matcher = SequenceMatcher(None, t12, t13, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                for x, y in zip(slots12[i1:i2], slots13[j1:j2]):
                    if isinstance(t12[slots12.index(x)], tuple):
                        continue
                    if tag == "replace" and similarity(k12, k13, x, y) < 0.5:
                        continue
                    votes.setdefault(x, {}).setdefault(y, 0)
                    votes[x][y] += 1
    for x, counter in votes.items():
        (y, n), *rest = sorted(counter.items(), key=lambda kv: -kv[1])
        if not rest or rest[0][1] * 2 <= n:
            pairs[x] = (y, n)
    return pairs


def main(argv):
    k12, k13 = K12(), K13()
    tables = collect(k12, k13)
    print(f"配上的虚表 {len(tables)} 对", flush=True)
    pairs = harvest(k12, k13, tables)
    path = Path(argv[0]) if argv else OUT
    existing = json.loads(path.read_text()) if path.exists() else {}
    added, taken = 0, {int(v[0], 16) for v in existing.values()}
    for x, (y, n) in pairs.items():
        if hex(x) not in existing and y not in taken:
            taken.add(y)
            existing[hex(x)] = [hex(y), "vt", round(similarity(k12, k13, x, y), 2)]
            added += 1
    path.write_text(json.dumps(existing, indent=0))
    print(f"虚函数对应 {len(pairs)} 个，新增 {added} 个，写到 {path}")
