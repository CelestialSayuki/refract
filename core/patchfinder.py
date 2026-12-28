"""ARM64 patchfinder 原语：按内容定位字符串引用和函数开头，不依赖固定偏移。

移植自 edwin170 的 Kernel64Patcher / kairos（patchfinder64.c，源自 xerub/tihmstar）。
内核补丁和 iBoot 补丁各用一个 xref64 变体，与各自工具的实现逐字对应。
两个变体都在文件偏移空间上工作：adrp 的页基址在 xref 计算里相互抵消，所以无需镜像基址。
"""
import struct

_M = 0xFFFFFFFFFFFFFFFF


def u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def w32(buf, off, value):
    struct.pack_into("<I", buf, off, value & 0xFFFFFFFF)


def _s32(x):
    return x - (1 << 32) if x & 0x80000000 else x


def xref64(buf, start, end, what):
    """iBoot 版（kairos）：跟踪 adrp/add/ldr/adr/ldr-literal，忽略以 SP 为基的伪引用，
    识别 BL 目标。返回首个计算出 what（文件偏移）的指令偏移，找不到返回 0。"""
    value = [0] * 32
    end &= ~3
    i = start & ~3
    while i < end:
        op = u32(buf, i)
        reg = op & 0x1F
        if (op & 0x9F000000) == 0x90000000:            # ADRP
            adr = _s32(((op & 0x60000000) >> 18) | ((op & 0xFFFFE0) << 8))
            value[reg] = ((adr << 1) + (i & ~0xFFF)) & _M
            i += 4
            continue
        elif (op & 0xFF000000) == 0x91000000:          # ADD (立即数)
            rn = (op >> 5) & 0x1F
            if rn == 0x1F:                             # 忽略 ADD Xn, SP
                value[reg] = 0
                i += 4
                continue
            shift = (op >> 22) & 3
            imm = (op >> 10) & 0xFFF
            if shift == 1:
                imm <<= 12
            elif shift > 1:
                i += 4
                continue
            value[reg] = (value[rn] + imm) & _M
        elif (op & 0xF9C00000) == 0xF9400000:          # LDR (立即数)
            rn = (op >> 5) & 0x1F
            imm = ((op >> 10) & 0xFFF) << 3
            if not imm:
                i += 4
                continue
            value[reg] = (value[rn] + imm) & _M
        elif (op & 0x9F000000) == 0x10000000:          # ADR
            adr = _s32(((op & 0x60000000) >> 18) | ((op & 0xFFFFE0) << 8))
            value[reg] = ((adr >> 11) + i) & _M
        elif (op & 0xFF000000) == 0x58000000:          # LDR literal
            value[reg] = (((op & 0xFFFFE0) >> 3) + i) & _M
        elif (op & 0xFC000000) == 0x94000000:          # BL
            imm = (op & 0x3FFFFFF) << 2
            if op & 0x2000000:
                imm |= 0xF << 28
            if ((i + _s32(imm & 0xFFFFFFFF)) & 0xFFFFFFFF) == what:
                return i
            i += 4
            continue
        if value[reg] == what and reg != 0x1F:
            return i
        i += 4
    return 0


def xref64_kernel(buf, start, end, what):
    """内核版（Kernel64Patcher）：与上同形，但不特判 SP、不识别 BL（与该工具逐字对应）。"""
    value = [0] * 32
    end &= ~3
    i = start & ~3
    while i < end:
        op = u32(buf, i)
        reg = op & 0x1F
        if (op & 0x9F000000) == 0x90000000:            # ADRP
            adr = _s32(((op & 0x60000000) >> 18) | ((op & 0xFFFFE0) << 8))
            value[reg] = ((adr << 1) + (i & ~0xFFF)) & _M
            i += 4
            continue
        elif (op & 0xFF000000) == 0x91000000:          # ADD (立即数)
            rn = (op >> 5) & 0x1F
            shift = (op >> 22) & 3
            imm = (op >> 10) & 0xFFF
            if shift == 1:
                imm <<= 12
            elif shift > 1:
                i += 4
                continue
            value[reg] = (value[rn] + imm) & _M
        elif (op & 0xF9C00000) == 0xF9400000:          # LDR (立即数)
            rn = (op >> 5) & 0x1F
            imm = ((op >> 10) & 0xFFF) << 3
            if not imm:
                i += 4
                continue
            value[reg] = (value[rn] + imm) & _M
        elif (op & 0x9F000000) == 0x10000000:          # ADR
            adr = _s32(((op & 0x60000000) >> 18) | ((op & 0xFFFFE0) << 8))
            value[reg] = ((adr >> 11) + i) & _M
        elif (op & 0xFF000000) == 0x58000000:          # LDR literal
            value[reg] = (((op & 0xFFFFE0) >> 3) + i) & _M
        if value[reg] == what:
            return i
        i += 4
    return 0


def bof64(buf, start, where):
    """从 where 向上找所在函数的开头（栈帧 prologue），找不到返回 0。"""
    while where >= start:
        op = u32(buf, where)
        if (op & 0xFFC003FF) == 0x910003FD:            # ADD X29, SP, #imm
            delta = (op >> 10) & 0xFFF
            if (delta & 0xF) == 0:
                prev = where - ((delta >> 4) + 1) * 4
                if (u32(buf, prev) & 0xFFC003E0) == 0xA98003E0:   # STP .., [SP,#-imm]!
                    return prev
                while where > start:
                    where -= 4
                    au = u32(buf, where)
                    if (au & 0xFFC003FF) == 0xD10003FF and ((au >> 10) & 0xFFF) == delta + 0x10:
                        return where       # SUB SP, SP, #imm
                    if (au & 0xFFC003E0) != 0xA90003E0:           # STP .., [SP,#imm]
                        where += 4
                        break
        where -= 4
    return 0
