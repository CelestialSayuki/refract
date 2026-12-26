"""gethostuuid 不问沙盒：iOS 的 xnu 对没有 com.apple.private.getprivatesysid 的进程再做
mac_system_check_info("hw.uuid")，macOS 的 xnu 没有这一步。macOS 守护进程的沙盒（如 apsd.sb 是 deny default、
没放行 system-info）于是拿不到主机 UUID：apsd 生成客户端证书时 UniqueDeviceID 为 nil，
-[NSMutableDictionary setObject:forKey:] 抛异常，开机即反复崩溃。

entitlement 检查之后的 cbz（没有 entitlement 才去问沙盒）改成 nop。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff0075b6ac4
OLD = 0x34000180                     # cbz w0, 0xfffffff0075b6af4（mac_system_check_info "hw.uuid"）
NEW = 0xD503201F                     # nop


class GethostuuidOpen(Patch):
    id = "kc.gethostuuid_open"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "gethostuuid 不做沙盒 hw.uuid 检查（同 macOS），apsd 拿得到主机 UUID"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("gethostuuid 的沙盒检查分支变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.gethostuuid-open.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
