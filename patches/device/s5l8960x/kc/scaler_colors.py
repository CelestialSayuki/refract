"""硬件缩放器在 A7 上不做 YUV→RGB：缩略图亮处发粉、暗处发青。

14 起写颜色矩阵的代码从颜色转换控制类搬进了 IosaColorManagerMSR2（组件版本 3）。A8 那行版本表跟着从 1 改成 3，
A7 那行没改，拿到的是基类，configureCSC 是空函数。13 给 A7 写的寄存器（0x600～0x63c）和 MSR2 写的相同，把 A7 那行也改成 3。
"""
import re
import struct

from core.patch import Patch

A8 = struct.pack("<8I", 3, 2, 3, 2, 3, 2, 0, 0)
A7 = struct.pack("<4I", 1, 2, 0, 0)
TABLE = re.compile(re.escape(A8) + b"(?:.{16})?" + b"(" + re.escape(A7) + b")", re.S)     # 15、16 中间多隔一行


class KcScalerColors(Patch):
    id = "kc.scaler_colors"
    layer = "kc"
    feature = "core"
    versions = ("ios14", "ios15", "ios16")
    requires = ()
    after = ("kc.native_drivers",)
    note = "A7 的硬件缩放器补上 YUV→RGB 颜色转换（缩略图颜色）"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        found = list(TABLE.finditer(data))
        if len(found) != 1:
            raise ValueError(f"缩放驱动的 A7 版本表匹配到 {len(found)} 处")
        struct.pack_into("<I", data, found[0].start(1), 3)
        out = ctx.wk("kc.scaler-colors.raw")
        open(out, "wb").write(data)
        return out
