"""AArch64 里和 PC 有关的几种指令：编码、取目标。补丁里要写跳转、adrp/add 时用这里的，不要自己拼位。

编码函数都是 (pc, 目标, …) → 指令字，够不着或没对齐抛 ValueError；取目标的函数认不出时返回 None。
"""
import struct

import numpy as np

NOP, RET = 0xd503201f, 0xd65f03c0
B, BL = 0x14000000, 0x94000000


def signed(value, bits):
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


# ------------------------------------------------------------------ 编码

def encode_pc(word, pc, target, bits, shift, alignment=4):
    """把 word 里 bits 位宽、起于 shift 的相对立即数改成指向 target。"""
    delta = target - pc
    if delta % alignment or not -(1 << (bits - 1)) <= delta // alignment < (1 << (bits - 1)):
        raise ValueError(f'PC-relative immediate out of range: {pc:#x} -> {target:#x}')
    mask = ((1 << bits) - 1) << shift
    return (word & ~mask) | (((delta // alignment) & ((1 << bits) - 1)) << shift)


def b(pc, target):
    return encode_pc(B, pc, target, 26, 0)


def bl(pc, target):
    return encode_pc(BL, pc, target, 26, 0)


def b_cond(pc, target, cond):
    return encode_pc(0x54000000 | cond, pc, target, 19, 5)


def cbz(pc, target, rt, *, x=True, nonzero=False):
    return encode_pc((0xb4000000 if x else 0x34000000) | nonzero << 24 | rt, pc, target, 19, 5)


def ldr_literal(pc, target, rt):
    return encode_pc(0x58000000 | rt, pc, target, 19, 5)


def set_adr(word, pc, target):
    """改 adrp / adr 指令字的立即数，寄存器不动。"""
    delta = (target >> 12) - (pc >> 12) if word >> 31 else target - pc
    if not -(1 << 20) <= delta < 1 << 20:
        raise ValueError(f'ADR/ADRP immediate out of range: {pc:#x} -> {target:#x}')
    return (word & 0x9f00001f) | (delta & 3) << 29 | (delta >> 2 & 0x7ffff) << 5


def adr(pc, target, rd):
    return set_adr(0x10000000 | rd, pc, target)


def adrp(pc, target, rd):
    return set_adr(0x90000000 | rd, pc, target)


def add_lo12(target, rd, rn=None):
    return 0x91000000 | (target & 0xfff) << 10 | (rd if rn is None else rn) << 5 | rd


def address(pc, target, rd):
    """adrp rd, 页; add rd, rd, 页内偏移 → 8 字节。"""
    return struct.pack('<II', adrp(pc, target, rd), add_lo12(target, rd))


def fix(code, labels, name, base, target, encode=bl):
    """汇编好的代码要放在 base：把 name 处的占位 nop 换成到 target 的跳转。"""
    if struct.unpack_from('<I', code, labels[name])[0] != NOP:
        raise ValueError(f'{name} 处不是占位 nop')
    struct.pack_into('<I', code, labels[name], encode(base + labels[name], target))


# ------------------------------------------------------------------ 取目标

def branch_target(word, pc):
    """b / bl / b.cond / cbz / cbnz / tbz / tbnz 的目标。"""
    if word & 0x7c000000 == 0x14000000:
        return pc + 4 * signed(word, 26)
    if word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000:
        return pc + 4 * signed(word >> 5, 19)
    if word & 0x7e000000 == 0x36000000:
        return pc + 4 * signed(word >> 5, 14)
    return None


def adr_target(word, pc):
    """adrp 的页地址 / adr 的地址。"""
    if word & 0x1f000000 != 0x10000000:
        return None
    value = signed((word >> 5 & 0x7ffff) << 2 | word >> 29 & 3, 21)
    return (pc & ~0xfff) + (value << 12) if word >> 31 else pc + value


def address_target(adrp_word, add_word, pc):
    """相邻的 adrp xN + add xN, xN 算出的地址。"""
    rd = adrp_word & 31
    if adrp_word & 0x9f000000 != 0x90000000 or add_word & 0xffc003ff != 0x91000000 | rd << 5 | rd:
        return None
    return adr_target(adrp_word, pc) + (add_word >> 10 & 0xfff)


# ------------------------------------------------------------------ 整段扫描（words 是 uint32 数组，返回下标和 uint64 目标地址）

def branches(words, base):
    """所有 b / bl。"""
    index = np.nonzero((words & 0x7c000000) == 0x14000000)[0]
    imm = words[index].astype(np.int64) & 0x3ffffff
    offset = 4 * (index + imm - ((imm >> 25) << 26))
    return index, np.uint64(base) + offset.astype(np.uint64)


def adrps(words, base):
    """所有 adrp（目标是页地址）。"""
    index = np.nonzero((words & 0x9f000000) == 0x90000000)[0]
    w = words[index].astype(np.int64)
    imm = (w >> 5 & 0x7ffff) << 2 | w >> 29 & 3
    offset = ((base & 0xfff) + 4 * index & ~0xfff) + (imm - ((imm >> 20) << 21) << 12)
    return index, np.uint64(base & ~0xfff) + offset.astype(np.uint64)
