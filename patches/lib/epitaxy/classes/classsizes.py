"""类的实例大小（12 与 13 对比）：OSMetaClass 构造调用 `OSMetaClass(name, super, size)` 前的 `mov w3,#size`、x1 = 类名字符串。

子类（A7 kext 里的类）的自有字段紧接在基类实例之后；基类实例大小变了，子类里按 12 布局写死的字段偏移就全错。
"""

import numpy as np

from patches.lib.epitaxy.classes.calls import branch_arrays
from patches.lib.epitaxy.match import distinct

def mov_w3(x):
    """`mov w3,#imm` 的两种编码：movz w3,#imm，或 orr w3,wzr,#逻辑立即数（0x100、0x80 这类 2 的幂/连续位常用后者）。返回值或 None。"""
    if (x & 0xffe0001f) == 0x52800003:
        return (x >> 5) & 0xffff
    if (x & 0xff8003e0) == 0x320003e0 and (x & 31) == 3:                  # orr w3,wzr,#imm（sf=0）
        n, immr, imms = (x >> 22) & 1, (x >> 16) & 0x3f, (x >> 10) & 0x3f
        if n or (~imms & 0x3f) == 0:
            return None
        length = (~imms & 0x3f).bit_length() - 1                 # 元素宽度 = 1 << length（ARM 的 HighestSetBit(N:NOT(imms))）
        if length < 1:
            return None
        size = 1 << length
        levels = size - 1
        if (imms & levels) == levels:
            return None
        pattern = (1 << ((imms & levels) + 1)) - 1
        rot = immr & levels
        if rot:
            pattern = ((pattern >> rot) | (pattern << (size - rot))) & ((1 << size) - 1)
        value = 0
        for i in range(0, 32, size):
            value |= pattern << i
        return value
    return None


def with_movk(value, reg, words):
    """value 是 `mov wREG` 的立即数，words 是它后面的指令：跟着 `movk wREG,#高位,lsl #16` 就并进去（≥64 KiB 的大小、偏移都这么拼）。"""
    for x in words:
        if (int(x) & 0x7fe0001f) == 0x72a00000 | reg:
            return value & 0xffff | ((int(x) >> 5) & 0xffff) << 16
    return value


def is_ctor(targets, ctor):
    """OSMetaClass 构造可以有几个版本：ctor 是一个地址或一组。"""
    first, *more = np.atleast_1d(np.array(ctor, np.uint64))
    out = targets == first
    for one in more:
        out |= targets == one
    return out


def _cstring(image, address):
    try:
        raw = image.kernel.read(address, 96)
    except ValueError:
        return None
    end = raw.find(b"\0")
    return raw[:end].decode("latin1") if end > 0 else None


def sizes(image, ctor, chunks, stub=None):
    """chunks = [(基址, bytes)]；返回 {类名: 实例大小}。"""
    out = {}
    for base, raw in chunks:
        w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
        sites, targets, link = branch_arrays(raw, base)
        sites, targets = sites[link], targets[link]
        if stub:                                                          # 桩换成真目标；同一个桩只解一次
            unique = distinct(targets)
            real = [stub(t, chunks) for t in unique.tolist()]
            targets = np.array([t if r is None else r for t, r in zip(unique.tolist(), real)], np.uint64)[np.searchsorted(unique, targets)]
        for site in sites[is_ctor(targets, ctor)].tolist():
            index, size, name = (site - base) // 4, None, None
            regs = {}
            for k in range(max(0, index - 12), index):
                x = int(w[k])
                if mov_w3(x) is not None:                                 # mov w3,#imm
                    size = with_movk(mov_w3(x), 3, w[k + 1:index])
                elif (x & 0x9f00001f) == 0x90000001:                      # adrp x1
                    imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
                    if imm & 0x100000:
                        imm -= 0x200000
                    regs["page"] = ((base + k * 4) & ~0xfff) + (imm << 12)
                elif (x & 0xffc003ff) == 0x91000021 and "page" in regs:   # add x1,x1,#imm
                    name = _cstring(image, regs["page"] + ((x >> 10) & 0xfff))
            if size and name:
                out[name] = size
    return out
