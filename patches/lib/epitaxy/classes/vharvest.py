"""虚函数的 12→13 对应：在两边都有的 kext 里，把同一个类的 12 虚表与 13 虚表按槽对齐。

pairs.json（harvest）只含被 bl 调用过的函数；虚函数多半只经虚表调用，要另收。
1. 12 虚表：代码里 adrp; add; add #0x10（data.vtables）。13 虚表：adrp; add 直接取槽 0，前 16 字节是 0,0。
2. 同一 kext 里 12 虚表与 13 虚表配对：槽函数指纹的交集最大者（交集 ≥ 30% 才配）。
3. 槽函数指纹序列对齐（difflib）；指纹相同的槽直接配对，等长的替换区间逐槽配对，骨架相似度 ≥ 0.5 才收。
结果合并进 pairs.json，来源记 "vt"。
"""
import json
import struct
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from patches.lib.epitaxy.classes import data
from patches.lib.epitaxy.classes.calls import fingerprint, fingerprints, similarities
from patches.lib.epitaxy.classes.harvest import OUT
from patches.lib.epitaxy.classes.images import K12, K13, per_kernel
from patches.lib.epitaxy.native import SequenceMatcher


def _pointers(cells):
    return cells >= np.uint64(0xfffffff000000000)


@per_kernel()
def vtables13(k13, bundle):
    """13 kext 代码里 adrp+add 指向的、头是 0,0 的虚表：{槽 0 地址: 槽数}。"""
    out = {}
    for base, raw in k13.code(bundle):
        _, targets = data.address_pairs(np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4"), base)
        starts = np.column_stack((targets - np.uint64(16), targets)).ravel()              # 单 add 取槽 0；两 add 的第一个取头
        for start, n in zip(starts.tolist(), data.extents(k13.kernel, starts, 1024, _pointers).tolist()):
            if n > 0:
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
            self.cache[address] = fingerprint(self.image.kernel, address)
        return self.cache[address]

    def warm(self, addresses):
        """这些一起算好。"""
        fresh = [a for a in dict.fromkeys(addresses) if a not in self.cache]
        self.cache.update(zip(fresh, fingerprints(self.image.kernel, fresh)))
        return self


def collect(k12, k13, only=None, starts=False):
    """[(bundle, slots12, slots13)]：同 kext、配上的虚表对；only 给定时只处理这些 bundle。"""
    tables = []
    for bundle in (only or k12.kexts):
        if bundle not in k13.kexts or not k12.code(bundle) or not k13.code(bundle):
            continue
        tables.append((bundle, {s: data.slot_targets(k12.kernel, s, n) for s, n in data.vtables(k12.kc, k12.stub(bundle), k12.kernel).items()},
                       {s: _slots13(k13, s, n) for s, n in vtables13(k13, bundle).items()}))
    fp12, fp13 = (FP(k).warm([x for row in tables for slots in row[side].values() for x in slots]).cache for side, k in ((1, k12), (2, k13)))
    out = []
    for bundle, v12, v13 in tables:
        order, holders = list(v13), defaultdict(list)                                       # 指纹 → 哪几张新虚表里有它
        sizes = [len(v13[s]) for s in order]
        for i, s in enumerate(order):
            for f in {fp13[x] for x in v13[s]} - {None}:
                holders[f].append(i)
        for s12, slots12 in v12.items():
            mine = {fp12[x] for x in slots12} - {None}
            if not mine or not order:
                continue
            common = Counter(i for f in mine for i in holders.get(f, ()))
            near = [i for i in common if abs(sizes[i] - len(slots12)) <= 12]
            best = min(near, key=lambda i: (-common[i], i)) if near else 0 if all(abs(n - len(slots12)) > 12 for n in sizes) else None
            if best is not None and common[best] >= 0.3 * len(mine):
                out.append((bundle, slots12, v13[order[best]], s12, order[best]) if starts else (bundle, slots12, v13[order[best]]))
    return out


def harvest(k12, k13, tables):
    fp12, fp13 = FP(k12), FP(k13)
    same, unsure = [], []                                                                   # 逐条候选 (x, y)；等长替换的还要看骨架相似度
    for _, slots12, slots13 in tables:
        t12 = [fp12(x) or ("?", x) for x in slots12]
        t13 = [fp13(x) or ("?", x) for x in slots13]
        matcher = SequenceMatcher(None, t12, t13, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                rows = [(x, y) for x, y in zip(slots12[i1:i2], slots13[j1:j2]) if fp12(x)]
                same += [(row, tag == "equal") for row in rows]
                unsure += rows if tag == "replace" else []
    unsure = list(dict.fromkeys(unsure))
    close = {row for row, sim in zip(unsure, similarities(k12, k13, unsure)) if sim >= 0.5}
    pairs, votes = {}, {}
    for (x, y), sure in same:
        if sure or (x, y) in close:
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
    added, taken = [], {int(v[0], 16) for v in existing.values()}
    for x, (y, n) in pairs.items():
        if hex(x) not in existing and y not in taken:
            taken.add(y)
            added.append((x, y))
    existing.update((hex(x), [hex(y), "vt", round(sim, 2)]) for (x, y), sim in zip(added, similarities(k12, k13, added)))
    path.write_text(json.dumps(existing, indent=0))
    print(f"虚函数对应 {len(pairs)} 个，新增 {len(added)} 个，写到 {path}")
