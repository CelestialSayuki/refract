"""USB 限制模式：IOAccessoryTRM 开机即把 USB Connect Shim 设成受限（只充电、数据线不通），
iOS 由用户态 ACM 按锁屏状态解除；macOS 用户态没有 ACM，iPad 永远不在主机上出现，usbmux/SSH 不通。

Shim 的设置入口（唯一调用者是 IOAccessoryTRM::_setPropertiesGated）把传入的受限标志固定为 0。
配合 boot-args IOUSBDeviceController-configuration=standardBringup（内核自配 usbmux）。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff005d8f350
OLD, NEW = 0x2A0103E2, 0x52800002          # mov w2, w1 → mov w2, #0


class UsbUnrestricted(Patch):
    id = "kc.usb_unrestricted"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "关 USB 限制模式（macOS 没有 ACM 来解除），主机经 usbmux 连得上"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("USB Connect Shim 受限设置入口变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.usb-unrestricted.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
