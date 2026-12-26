"""iopolicysys 磁盘类型的 IOPOL_SCOPE_DARWIN_BG 只在 macOS 内核实现，iOS 内核直接 ENOTSUP。
xpcproxy 按 plist 的低优先级后台 IO 调 setiopolicy_np(DISK, DARWIN_BG, THROTTLE)，失败即断言
（warmd 一直起不来）。改成返回 0、不生效。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff00758d5cc                  # case DARWIN_BG：mov w0, #ENOTSUP; b 返回
OLD, NEW = 0x528005A0, 0x52800000          # mov w0, #0x2d → mov w0, #0


class IopolicyDarwinBg(Patch):
    id = "kc.iopolicy_darwin_bg"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "setiopolicy_np 的 DARWIN_BG scope 返回成功（xpcproxy 设置失败会断言）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("iopolicysys DARWIN_BG 分支变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.iopolicy-darwin-bg.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
