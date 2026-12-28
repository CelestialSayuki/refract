"""kext 代码里的跨 kext 调用与函数指纹。"""
import functools

import numpy as np

from patches.lib.epitaxy import native


def words(raw):
    return np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")


def branch_arrays(raw, base):
    """代码里全部 bl/b：(调用点, 目标, 是不是 bl) 三个数组，按地址排序。"""
    w = words(raw)
    i = np.nonzero((w & 0x7c000000) == 0x14000000)[0]
    offset = (w[i] & 0x3ffffff).astype(np.int64)
    offset -= offset >> 25 << 26
    site = np.uint64(base) + (4 * i).astype(np.uint64)
    return site, site + (4 * offset).astype(np.uint64), w[i] >> 31 == 1


@functools.lru_cache(maxsize=1024)
def branch_sites(raw, base):
    """代码里全部 bl/b：((调用点, 目标, 'bl'|'b'), …)，按地址排序。"""
    site, target, link = branch_arrays(raw, base)
    return tuple(zip(site.tolist(), target.tolist(), ("bl" if x else "b" for x in link.tolist())))


def externals(chunks, stub_target=None):
    """chunks = [(基址, bytes)]（一个 kext 的代码）。返回按调用点排序的 [(调用点, 目标, 种类)]，目标在 kext 代码之外。
    stub_target(va, chunks)：13 的 kext 要先过桩函数（返回 GOT 里的真目标；不是桩返回 None），桩本身不算外部。"""
    def inside(va):
        return functools.reduce(np.logical_or, [(va >= np.uint64(b)) & (va < np.uint64(b + len(r))) for b, r in chunks])
    out = []
    for base, raw in chunks:
        site, target, link = branch_arrays(raw, base)
        own = inside(target)
        if stub_target and own.any():
            unique, back = np.unique(target[own], return_inverse=True)
            real = np.array([stub_target(t, chunks) or 0 for t in unique.tolist()], np.uint64)
            real[inside(real)] = 0
            target[own] = real[back]
            own &= target == 0
        out += zip(site[~own].tolist(), target[~own].tolist(), np.where(link[~own], "bl", "b").tolist())
    return out


def fingerprints(kernel, addresses):
    """各函数从头到第一个 ret（最多 512 条）的指纹：抹掉 b/bl/adrp 的偏移，只留指令骨架；没有 ret、不在文件里的给 None。
    编译器和版本变了形态就对不上，只当"整函数一致"的快速命中用。"""
    return native.fingerprints(kernel.data, kernel.offsets(addresses, 2048))


def similarities(k12, k13, pairs):
    """[(旧函数, 新函数)] 逐对的骨架相似度 0..1（difflib），看到第一个 ret 或 256 条。"""
    if not pairs:
        return []
    a, b = (k.kernel.offsets(side, 1024) for k, side in zip((k12, k13), zip(*pairs)))
    return native.ratios(k12.kernel.data, a, k13.kernel.data, b)


def _place(kernel, address, size):
    try:
        return kernel.offset(address, size)
    except ValueError:
        return -1


def fingerprint(kernel, address):
    return native.fingerprint(kernel, _place(kernel, address, 2048))


def similarity(k12, k13, a, b):
    return native.ratio(k12.kernel, _place(k12.kernel, a, 1024), k13.kernel, _place(k13.kernel, b, 1024))
