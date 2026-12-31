"""内存紧张时先换出、换不动了再杀进程（照 macOS）；做法同 macos12/kc/swap_first.py，14.8 的计数器布局不同，代码放进 prelink 空隙。

上机（1 GB）：vm.compressor_mode=4，压缩器占到一半内存，vm.swapusage 仍是 0，只见 jetsam 杀进程。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc import _sites

SOURCE = Path(__file__).with_name("swap_first.S")
REGION = 0xfffffff000000000


class SwapFirst(Patch):
    id = "kc.swap_first"
    layer = "kc"
    feature = "macos"
    after = ("kc.mac_graphics", "kc.audit_sessions", "kc.boot_words")
    note = "内存紧张时先用交换区，用尽才杀进程（照 macOS）"

    def apply(self, ctx, art):
        kernel, cfg = Kernel(art), _sites.load(ctx, "SWAP_FIRST")
        for va, word in cfg["fingerprints"].items():
            if struct.unpack("<I", kernel.read(va, 4))[0] != word:
                raise ValueError(f"compressor_needs_to_swap @ {va:#x} 原指令不符")
        site = cfg["site"]
        symbols = {"kernel_should_swap": cfg["should_swap"], "kernel_kill": site + 4,
                   "kernel_flag_page": cfg["flag_page"], "kernel_swap_page": cfg["swap_page"]}
        objs = kcc.compile_sources([SOURCE], ctx.wk("swap_first"), cfg["offsets"])
        size = len(kcc.link(objs, REGION, REGION, dict.fromkeys(symbols, REGION))[0])
        base = allocate_prelink(kernel, size)
        code, data_size, labels = kcc.link(objs, base, 0, symbols)
        if data_size:
            raise ValueError("swap_first 不应有可写数据")
        data = bytearray(kernel.data)
        at = kernel.offset(base, len(code))
        data[at:at + len(code)] = code
        struct.pack_into("<I", data, kernel.offset(site, 4), isa.b(site, labels["hk_swap_first"]))
        out = Path(ctx.wk("swap_first")) / "kc.swap_first.raw"
        out.write_bytes(data)
        return str(out)
