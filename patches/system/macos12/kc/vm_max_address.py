"""用户态地址空间上限从 63GB 抬到 256GB，并把 GPU Carveout 保留区缩到 16GB（Gigacage、nano zone 能放下）。"""
import struct

from patches.lib.epitaxy import isa
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD_MAX = 0xFC0000000
NEW_MAX = 0x4000000000
CARVEOUT_BASE, CARVEOUT_OLD, CARVEOUT_NEW = 0x1000000000, 0x6000000000, 0x400000000


def _orr_xzr(val, rd):
    """编码 64 位 `orr xd, xzr, #val`（连续 1 的 bitmask 立即数）。"""
    assert val and not (val & (val - 1) & (val + (val & -val)))   # 单段连续 1
    lsb = (val & -val).bit_length() - 1
    ones = val.bit_count()
    return 0xB24003E0 | (((64 - lsb) & 63) << 16) | ((ones - 1) << 10) | rd


class VmMaxAddress(KernelStep):
    id = "kc.vm_max_address"
    feature = "macos"
    note = "用户地址空间上限 63GB → 256GB，GPU Carveout 384GB → 16GB（Gigacage、nano zone 能放下）"

    def edit(self, ctx, ed):
        cfg = _sites.load(ctx, "VM_MAX_ADDRESS")
        kernel, data = ed.kernel, ed.data
        for va in cfg["sites"]:
            off = kernel.offset(va, 4)
            word = struct.unpack_from("<I", data, off)[0]
            rd = word & 31
            if word != _orr_xzr(OLD_MAX, rd):
                raise ValueError(f"MACH_VM_MAX_ADDRESS 指令变化 {va:#x}: {word:#x}")
            struct.pack_into("<I", data, off, _orr_xzr(NEW_MAX, rd))

        limit_site = cfg["limit_site"]
        off = kernel.offset(limit_site, 8)
        if struct.unpack_from("<II", data, off) != cfg["limit_old"]:
            raise ValueError("建用户 map 的内存上限选择代码变化")
        struct.pack_into("<II", data, off, _orr_xzr(NEW_MAX, 2),
                         isa.b(limit_site + 4, cfg["limit_join"]))

        off = kernel.offset(cfg["carveout"], 16)
        base, size = struct.unpack_from("<QQ", data, off)
        if (base, size) != (CARVEOUT_BASE, CARVEOUT_OLD):
            raise ValueError(f"GPU Carveout 表项变化: ({base:#x}, {size:#x})")
        struct.pack_into("<Q", data, off + 8, CARVEOUT_NEW)
