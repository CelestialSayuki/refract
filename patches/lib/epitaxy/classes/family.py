"""A7 kext 的类继承链与"必须一起搬的基类闭包"。

从 12 全内核的 OSMetaClass 构造调用 `OSMetaClass(x0=元类对象, x1=类名, x2=父元类对象, w3=实例大小)` 收集 {元类对象: 类名/父/大小/所在 kext}，
再把 13 的同名类大小拼上来。沿父链往上，直到：父是内核类，或父类在 13 里同名且大小相同（布局兼容，可以直接继承 13 的）。
链上"大小不同的共有 kext 基类"就是必须整族搬的基类。
"""

import struct

import numpy as np

from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.calls import branch_arrays
from patches.lib.epitaxy.classes.classsizes import _cstring, is_ctor, mov_w3, with_movk
from patches.lib.kernel.merged_kc import va_of
from patches.lib.epitaxy.classes.images import per_kernel

PORT = port.current()


@per_kernel()
def metaclasses12(k12, ctors=PORT.CTOR12):
    """{元类对象地址: dict(name, size, super, site)}，扫整个 12 的 __TEXT_EXEC。ctors：这个内核的 OSMetaClass 构造。"""
    out = {}
    for base, raw in k12.texts():
        out.update(_metaclasses(k12, base, raw, ctors))
    if PORT.SPLIT_OLD or PORT.DEEP_NEW and ctors == PORT.CTOR13:
        for base, raw in k12.texts():
            for address, m in {**_tracked(k12, base, raw, ctors), **_passed_in(k12, base, raw, out, ctors)}.items():
                out.setdefault(address, m)
    return out


def _passed_in(k12, base, raw, known, ctors):
    """不带优化编译的 kext：元类构造单独成函数，x0 是调用者传进来的，经栈倒手。名字、父类、大小就近取，x0 沿调用者往上找。"""
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    sites, targets, link = branch_arrays(raw, base)
    seen, callers, out = {m["site"] for m in known.values()}, {}, {}
    for s, t in zip(sites.tolist(), targets.tolist()):
        callers.setdefault(t, []).append(s)
    ends = np.nonzero(w == 0xd65f03c0)[0]

    def this_at(site, depth):
        index = (site - base) // 4
        value = _trace(k12, w, base, index, 0, 4, 2)
        if value or not depth:
            return value
        at = int(np.searchsorted(ends, index))
        start = int(ends[at - 1]) + 1 if at else 0
        return next(filter(None, (this_at(c, depth - 1) for c in callers.get(base + 4 * start, ()))), None)
    for site in sites[link & is_ctor(targets, ctors)].tolist():
        if site in seen:
            continue
        index = (site - base) // 4
        name, up = _trace(k12, w, base, index, 1, 14, 3), _trace(k12, w, base, index, 2, 14, 3)
        size = next((with_movk(mov_w3(int(w[k])), 3, w[k + 1:index]) for k in range(index - 1, max(0, index - 14), -1) if mov_w3(int(w[k])) is not None), None)
        this = name and size and this_at(site, 3)
        if this:
            out[this] = dict(name=_cstring(k12, name), size=size, super=up, site=site)
    return out


def _tracked(k12, base, raw, ctors):
    """_metaclasses 漏掉的写法（内核本体的 `adr`，大初始化函数里的 `add x0, x19, #偏移`）：从函数开头顺着跟寄存器，过调用只留 x19 以上。"""
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    sites, targets, link = branch_arrays(raw, base)
    wanted = {(s - base) // 4 for s in sites[link & is_ctor(targets, ctors)].tolist()}
    ends = np.nonzero(w == 0xd65f03c0)[0]
    out, done = {}, -1
    for index in sorted(wanted):
        if index <= done:
            continue
        at = int(np.searchsorted(ends, index))
        start, done = int(ends[at - 1]) + 1 if at else 0, int(ends[at]) if at < len(ends) else len(w)
        regs = {}
        for k in range(start, done):
            x, pc = int(w[k]), base + 4 * k
            d, n = x & 31, (x >> 5) & 31
            if k in wanted:
                if regs.get(0) and regs.get(1) and regs.get(3):
                    out[regs[0]] = dict(name=_cstring(k12, regs[1]), size=regs[3], super=regs.get(2), site=pc)
            if x >> 26 == 0x25 or x & 0xfffffc1f == 0xd63f0000:                                 # bl / blr
                regs = {r: v for r, v in regs.items() if r >= 19}
            elif x & 0x1f000000 == 0x10000000:                                                  # adr / adrp
                regs[d] = isa.adr_target(x, pc)
            elif x & 0xff800000 == 0x91000000:                                                  # add xd, xn, #imm
                regs[d] = regs[n] + (((x >> 10) & 0xfff) << (12 if x & 0x400000 else 0)) if n in regs else None
            elif x & 0xffe0ffe0 == 0xaa0003e0:                                                  # mov xd, xm
                regs[d] = regs.get((x >> 16) & 31)
            elif d == 3 and mov_w3(x) is not None:
                regs[3] = with_movk(mov_w3(x), 3, w[k + 1:k + 3])
            elif x & 0x7fe0001f == 0x72a00003:                                                  # movk w3：上一条已经并进去
                pass
            elif x & 0xffc00000 == 0xf9400000 and regs.get(n):                                  # ldr xd, [xn, #imm]
                try:
                    regs[d] = va_of(struct.unpack("<Q", k12.kernel.read(regs[n] + (((x >> 10) & 0xfff) << 3), 8))[0])
                except ValueError:
                    regs[d] = None
            elif d in regs and x & 0x0a000000 != 0x08000000 and x & 0x1c000000 != 0x14000000:    # 其他写 xd 的指令
                regs[d] = None
            regs = {r: v for r, v in regs.items() if v is not None}
    return out


def _metaclasses(k12, base, raw, ctors):
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    out = {}
    sites, targets, link = branch_arrays(raw, base)
    for site in sites[link & is_ctor(targets, ctors)].tolist():
        index = (site - base) // 4
        regs, size = {}, None
        for k in range(max(0, index - 14), index):
            x = int(w[k])
            if x == 0xd65f03c0 or (x & 0xfc000000) == 0x14000000:                             # 前一个函数到此为止
                regs, size = {}, None
            elif mov_w3(x) is not None:
                size = with_movk(mov_w3(x), 3, w[k + 1:index])
            elif (x & 0x9f000000) == 0x90000000:
                imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
                if imm & 0x100000:
                    imm -= 0x200000
                regs[x & 31] = ((base + k * 4) & ~0xfff) + (imm << 12)
            elif (x & 0xffc00000) == 0x91000000 and ((x >> 5) & 31) in regs and (x & 31) == ((x >> 5) & 31):
                regs[x & 31] = regs[(x >> 5) & 31] + ((x >> 10) & 0xfff)
            elif (x & 0xffe0ffe0) == 0xaa0003e0 and ((x >> 16) & 31) in regs:                  # mov xd, xm
                regs[x & 31] = regs[(x >> 16) & 31]
            elif (x & 0xffc00000) == 0xf9400000 and ((x >> 5) & 31) in regs:                  # ldr xt,[xn,#imm]：经内核指针表槽取父元类
                try:
                    regs[x & 31] = va_of(struct.unpack("<Q", k12.kernel.read(regs[(x >> 5) & 31] + (((x >> 10) & 0xfff) << 3), 8))[0])
                except ValueError:
                    regs.pop(x & 31, None)
        if 2 not in regs:                                         # x2 来自 mov x2,x19 之类：往回找到函数里更早的定义
            regs[2] = _trace(k12, w, base, index, 2, 1200, 3)
        if 0 in regs and 1 in regs and size:
            out[regs[0]] = dict(name=_cstring(k12, regs[1]), size=size, super=regs.get(2), site=site)
    return out


def _trace(k12, w, base, index, reg, window, depth):
    """在 index 之前最多 window 条指令里找 reg 最近一次写入的值（adrp+add / ldr 指针槽 / mov 另一个寄存器），找不到返回 None。"""
    if depth == 0:
        return None
    for k in range(index - 1, max(0, index - window), -1):
        x = int(w[k])
        if (x & 31) != reg:                                                    # 只看目的寄存器是 reg 的指令
            continue
        if (x & 0xffe0ffe0) == 0xaa0003e0 and (x & 31) == reg:                 # mov reg, xm
            return _trace(k12, w, base, k, (x >> 16) & 31, window, depth - 1)
        if (x & 0xffc00000) == 0x91000000 and (x & 31) == reg and ((x >> 5) & 31) == reg:   # add reg, reg, #imm（前面应是 adrp）
            prev = _trace(k12, w, base, k, reg, 4, depth - 1)
            return None if prev is None else prev + ((x >> 10) & 0xfff)
        if (x & 0x9f000000) == 0x90000000 and (x & 31) == reg:                  # adrp
            imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
            if imm & 0x100000:
                imm -= 0x200000
            return ((base + k * 4) & ~0xfff) + (imm << 12)
        if (x & 0xffc00000) == 0xf9400000 and (x & 31) == reg:                  # ldr reg,[xn,#imm]
            addr = _trace(k12, w, base, k, (x >> 5) & 31, 4, depth - 1)
            if addr is None:
                return None
            try:
                return va_of(struct.unpack("<Q", k12.kernel.read(addr + (((x >> 10) & 0xfff) << 3), 8))[0])
            except ValueError:
                return None
        # 低 5 位恰好等于 reg 的其它指令（分支偏移等）不是写 reg，继续往前找
    return None
