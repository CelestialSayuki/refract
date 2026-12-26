"""虚表继承关系与槽位映射（12→13）。

A7 kext 的类虚表 = 基类虚表（继承槽，其中一部分被自己覆盖）+ 自己新增的虚函数。13 里要重建成：
13 的基类虚表 + 覆盖（按 12→13 的槽下标映射落位）+ 新增槽（接在后面）。
slot_map：同一个类在 12 和 13 的虚表（共有 kext）按槽函数指纹对齐，得 12 槽下标 → 13 槽下标。
"""

from patches.lib.epitaxy.classes.images import per_kernel
from patches.lib.epitaxy.classes.vharvest import FP
from patches.lib.epitaxy.native import SequenceMatcher


def slot_map(k12, k13, slots12, slots13):
    """两个虚表的槽按指纹对齐：{12 下标: 13 下标}（只含指纹相同或等长替换区间里的对应）。"""
    fp12, fp13 = FP(k12), FP(k13)
    t12 = [fp12(x) or ("?", i) for i, x in enumerate(slots12)]
    t13 = [fp13(x) or ("?", ~i) for i, x in enumerate(slots13)]
    out = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, t12, t13, autojunk=False).get_opcodes():
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                out[i1 + k] = j1 + k
    return out


@per_kernel()
def function_starts(image, bundle):
    """kext 内函数起点的启发式：紧跟 ret / 无条件 b / br / udf / brk 的位置，加上被 bl 到的内部目标和第 0 个字。"""
    import numpy as np
    from patches.lib.epitaxy.classes.calls import branch_sites
    out = set()
    for base, raw in image.code(bundle):
        w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
        ends = ((w == 0xD65F03C0) | ((w & 0xfc000000) == 0x14000000) | ((w & 0xfffffc1f) == 0xD61F0000) |
                (w == 0) | ((w & 0xffe0001f) == 0xD4200000))
        for i in np.nonzero(ends[:-1])[0]:
            nxt = int(w[i + 1])
            if nxt != 0 and not ((nxt & 0xffe0001f) == 0xD4200000):
                out.add(base + (int(i) + 1) * 4)
        out.add(base)
        for _, target, kind in branch_sites(raw, base):
            if kind == "bl" and base <= target < base + len(raw):
                out.add(target)
    return sorted(out)


@per_kernel()
def scan_vtables(image, segname="__DATA_CONST", limit=1024):
    """直接扫内核数据段里所有 `0,0,指针…` 开头的虚表：{起点(两个 0 的位置): 槽数}。不依赖 kext 代码引用，内核自己的类也能找到。
    12 的槽是链式编码，13 是直接 VA；两种都认。"""
    import numpy as np
    out = {}
    for lo, hi in image.ranges(segname):
        _scan(np.frombuffer(image.kernel.read(lo, (hi - lo) // 8 * 8), dtype="<u8"), lo, limit, out)
    return out


def _scan(q, base, limit, out):
    import numpy as np
    low = q & np.uint64(0xfffffffff)
    ptr = (q != 0) & (((q >= np.uint64(0xfffffff000000000)) & (q < np.uint64(0xfffffff100000000))) |      # 0xffff…ffc0 这类是多重继承的 offset-to-top，不是指针
                      (((q >> np.uint64(36)) != 0) & (low >= np.uint64(0x004000000)) & (low < np.uint64(0x0ff000000))))
    n, at = len(q), 0
    ends = np.append(np.nonzero(~ptr)[0], n)
    for i in np.nonzero((q[:-3] == 0) & (q[1:-2] == 0) & ptr[2:-1])[0].tolist():
        if i >= at:                                                      # 从上一张虚表的末尾接着找
            at = min(int(ends[np.searchsorted(ends, i + 2)]), i + 2 + limit)
            out[base + i * 8] = at - i - 2
