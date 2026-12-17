"""apple80211 ioctl（SIOCGA80211/SIOCSA80211）放开权限：iOS 的 IO80211Family 只放行带
com.apple.wlan.authentication 的进程（root 也不行，返回 EACCES）。macOS 上 CoreWLAN/Apple80211 由各应用进程
直接发 ioctl（Setup Assistant、系统设置、菜单栏），Apple80211GetIfListCopy 对每块网卡探一次 ioctl，
全被拒就报 -3903（没有 Wi-Fi 网卡）。

IO80211Family 的权限检查函数（各 ioctl 入口共用，判 entitlement 后再判一项兜底）改成恒返回真。
"""
import struct

from core.patch import Patch
from patches.lib.kernel import Kernel

SITE = 0xfffffff00620b084
OLD = (0xD100C3FF, 0xA9014FF4)                     # sub sp, sp, #0x30; stp x20, x19, [sp, #0x10]
NEW = (0x52800020, 0xD65F03C0)                     # mov w0, #1; ret


class WlanIoctlOpen(Patch):
    id = "kc.wlan_ioctl_open"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "apple80211 ioctl 不要求 wlan entitlement（macOS 应用直接调 CoreWLAN）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 8)
        if struct.unpack_from("<2I", data, off) != OLD:
            raise ValueError("IO80211 ioctl 权限检查函数变化")
        struct.pack_into("<2I", data, off, *NEW)
        out = ctx.wk("kc.wlan-ioctl-open.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
