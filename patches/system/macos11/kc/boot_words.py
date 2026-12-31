"""首次开机必需的小改：按机型表（kc_sites 的 WORDS）逐条核对原指令后替换。各项的来由见表里的注释。"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc import _sites


class BootWords(Patch):
    id = "kc.boot_words"
    layer = "kc"
    feature = "macos"
    requires = ("kc.base",)
    note = "挂载检查、xpcproxy、USB、JIT、交换文件、用户地址空间等首次开机必需的小改"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for name, (va, old, new) in _sites.load(ctx, "WORDS").items():
            off = kernel.offset(va, 4 * len(old))
            if struct.unpack_from(f"<{len(old)}I", data, off) != old:
                raise ValueError(f"{name} @ {va:#x} 原指令不符")
            struct.pack_into(f"<{len(new)}I", data, off, *new)
        out = ctx.wk("kc.boot-words.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
