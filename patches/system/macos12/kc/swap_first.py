"""内存紧张时先换出、换不动了再杀进程（照 macOS），不再一判定"该换出"就叫醒 jetsam。

跳板见 swap_first.S；各机型站点与指令指纹由 ports 的 kc_sites 提供。配合 kc.swap_files（640 MB → 4 GB）。
"""
import struct
from pathlib import Path

from patches.lib.kernel import kcc
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

SOURCE = Path(__file__).with_name("swap_first.S")


class SwapFirst(KernelStep):
    id = "kc.swap_first"
    feature = "macos"
    settings = {"kernel_more_swap": True}
    switch = "kernel_more_swap"
    note = "内存紧张时先用交换区，用尽才杀进程（照 macOS）"

    def edit(self, ctx, ed):
        cfg = _sites.load(ctx, "SWAP_FIRST")
        site, should_swap, flag_page = cfg["site"], cfg["should_swap"], cfg["flag_page"]
        room, room_end = cfg["room"], cfg["room_end"]
        skip, skip_to = cfg["skip"], cfg["skip_to"]

        kernel, data = ed.kernel, ed.data
        for va, word in cfg["fingerprints"].items():
            if struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0] != word:
                raise ValueError(f"compressor_needs_to_swap @ {va:#x} 原指令不符")
        symbols = {"kernel_should_swap": should_swap, "kernel_kill": site + 4, "kernel_flag_page": flag_page}
        objs = kcc.compile_sources([SOURCE], Path(ctx.wk("swap_first")))
        code, data_size, labels = kcc.link(objs, room, 0, symbols)
        if data_size or labels["hk_swap_first"] != room or len(code) > room_end - room:
            raise ValueError("新代码放不进让出的位置")
        for s, target in ((site, room), (skip, skip_to)):
            struct.pack_into("<I", data, kernel.offset(s, 4), 0x14000000 | (target - s) >> 2 & 0x3ffffff)   # b
        off = kernel.offset(room, len(code))
        data[off:off + len(code)] = code
