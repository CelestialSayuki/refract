"""kext 代码里的跨 kext 调用与函数指纹。"""
import functools
import hashlib

import numpy as np

RET = 0xD65F03C0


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
    ranges = [(b, b + len(r)) for b, r in chunks]
    out = []
    for base, raw in chunks:
        for site, target, kind in branch_sites(raw, base):
            if any(lo <= target < hi for lo, hi in ranges):
                real = stub_target(target, chunks) if stub_target else None
                if real is not None and not any(lo <= real < hi for lo, hi in ranges):
                    out.append((site, real, kind))
            else:
                out.append((site, target, kind))
    return out


def fingerprint(raw, at, limit=512):
    """函数从 at 起到第一个 ret（最多 limit 个字）的指纹：抹掉 b/bl/adrp 的偏移与 add/ldr/str 的页内偏移，只留指令骨架。
    编译器和版本变了形态就对不上，只当"整函数一致"的快速命中用。"""
    w = words(raw[at:at + limit * 4])
    stop = np.nonzero(w == RET)[0]
    if not len(stop):
        return None
    w = w[:stop[0] + 1].copy()
    branch, page = (w & 0x7c000000) == 0x14000000, (w & 0x9f000000) == 0x90000000
    w[branch] &= 0xfc000000
    w[page] &= 0x9f00001f
    return hashlib.sha1(w.tobytes()).hexdigest()
