"""交换文件数量上限 5 → 32（每个 128 MB：640 MB → 4 GB）。"""
import struct

from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

FILES = 32


class SwapFiles(KernelStep):
    id = "kc.swap_files"
    feature = "macos"
    settings = {"kernel_more_swap": True}
    switch = "kernel_more_swap"
    note = "交换文件上限 5 → 32 个（640 MB → 4 GB）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        for va, old, rd in _sites.load(ctx, "SWAP_FILES"):
            off = kernel.offset(va, 8)
            if struct.unpack_from("<II", data, off) != old:
                raise ValueError(f"swap 文件上限指令变化 {va:#x}")
            struct.pack_into("<I", data, off, 0x52800000 | (FILES << 5) | rd)     # mov w<rd>, #FILES
