"""内置 NAND 按内置盘处理：IOMediaIcon 用 Internal.icns（"关于本机 → 储存空间"、磁盘工具的磁盘图标）。

IOBlockStorageDriver 建 IOMedia 时按底层设备的 Protocol Characteristics → Physical Interconnect Location
选图标：可移除 → Removable.icns；没有这个字典 / 没有位置键 / 值为 External → External.icns；否则 Internal.icns。
iPad 的 IONANDBlockDevice 不带 Protocol Characteristics（iOS 不显示磁盘图标），于是落到外置盘图标。
把"没有 Protocol Characteristics 字典"那一支改成 Internal.icns（0xfffffff005b11654 起：adrp/add x23 → 串）：
这台机器上不带该字典的块设备只有板载 NAND 的几个分区；USB 等外接盘都会声明位置，判断不受影响。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff005b11658                  # add x23, x23, #0xd10（"External.icns"，同页的 adrp 在前一条）
OLD, NEW = 0x913442F7, 0x9135BAF7          # → add x23, x23, #0xd6e（"Internal.icns"）


class NandInternalIcon(Patch):
    id = "kc.nand_internal_icon"
    layer = "kc"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    requires = ("kc.j81_clean",)
    note = "板载 NAND 的磁盘图标用内置盘（没有 Protocol Characteristics 时按 Internal）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("IOBlockStorageDriver 图标选择处变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.nand-internal-icon.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
