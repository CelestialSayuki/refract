"""驱动在栈上拼的结构变大了（PORT.GROWN_STACK = {kext: {(旧大小, 新大小): {结构内旧偏移: 新偏移}}}）。

按“把旧大小清零 / 复制到 sp+k”认出这些函数：栈帧放大，结构后面的局部变量整体后移，长度换成新的。认不出结构在哪就报错。
函数开头按序言认（sub sp, sp, #帧 到下一个序言）。
"""


def _mov(word):
    """movz w, #imm → (寄存器, 值)"""
    return (word & 31, word >> 5 & 0xffff) if word & 0xffe00000 == 0x52800000 else None


def _prologue(word):
    return word & 0xffc07fff == 0xa9807bfd or word & 0xffc003e0 == 0xa98003e0 or word & 0xffc003e0 == 0x6d8003e0 or word & 0xffc003ff == 0xd10003ff


def _frame(word):
    """sub/add sp, sp, #imm → imm"""
    return word >> 10 & 0xfff if word & 0xbfc003ff == 0x910003ff else None


def _stack_offset(word):
    """以 sp 为基址的访问或取地址 → (偏移, 换成新偏移的函数)。"""
    if word >> 5 & 31 != 31:
        return None
    if word & 0x3b000000 == 0x39000000:                                       # ldr/str 无符号偏移
        scale = 4 if word >> 26 & 1 and word >> 23 & 1 else word >> 30
        shift, bits, unit = 10, 12, 1 << scale
    elif word & 0x3a000000 == 0x28000000:                                     # ldp/stp
        shift, bits, unit = 15, 7, (4 << (word >> 30)) if word >> 26 & 1 else (8 if word >> 31 else 4)
    elif word & 0xffc00000 == 0x91000000 and word & 31 != 31:                 # add xd, sp, #imm
        shift, bits, unit = 10, 12, 1
    else:
        return None
    mask = (1 << bits) - 1

    def put(off):
        if off % unit or off // unit > mask:
            raise ValueError(f"栈偏移 {off:#x} 编不进 {word:#010x}")
        return word & ~(mask << shift) | off // unit << shift
    return (word >> shift & mask) * unit, put


def rewrites(words, base, grown):
    """words：一段代码的指令。返回 {地址: (旧指令, 新指令)}。"""
    out = {}
    for (old, new), moved in grown.items():
        sites = [i for i, w in enumerate(words) if (m := _mov(w)) and m[0] in (1, 2) and m[1] == old]
        done = set()
        for site in sites:
            start = next((i for i in range(site, -1, -1) if words[i] & 0xffc003ff == 0xd10003ff), None)
            if start is None:
                raise ValueError(f"{base + 4 * site:#x}: 用到了结构大小 {old:#x}，找不到栈帧")
            if start in done:
                continue
            done.add(start)
            end = next((i for i in range(start + 1, len(words)) if _prologue(words[i])), len(words))
            body = range(start, end)
            at = set()
            for i in body:
                if not ((m := _mov(words[i])) and m[0] in (1, 2) and m[1] == old):
                    continue
                target = next((words[j] for j in range(i - 1, max(i - 6, start), -1) if words[j] & 31 == 0 and words[j] & 0xffc003e0 == 0x910003e0), None)
                if target is None:
                    raise ValueError(f"{base + 4 * i:#x}: 长度 {old:#x} 对应的缓冲区不在栈上")
                at.add(target >> 10 & 0xfff)
                out[base + 4 * i] = words[i], words[i] & ~(0xffff << 5) | new << 5
            if len(at) != 1:
                raise ValueError(f"{base + 4 * start:#x}: 栈上有 {len(at)} 个这种结构")
            obj, frame = at.pop(), _frame(words[start])
            grow = new - old + 15 & ~15
            for i in body:
                w = words[i]
                if _frame(w) == frame:
                    out[base + 4 * i] = w, w & ~(0xfff << 10) | (frame + grow) << 10
                elif (hit := _stack_offset(w)) and _frame(w) is None:
                    off, put = hit
                    to = off + grow if off >= obj + old else obj + moved[off - obj] if off - obj in moved else off
                    if to != off:
                        out[base + 4 * i] = w, put(to)
    return out
