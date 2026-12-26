"""bsd_init 挂根卷后 VNOP_IOCTL(rootvp, FSIOC_KERNEL_ROOTAUTH) 要求根卷已验证，否则
panic("rootvp not authenticated after mounting")。macOS 系统卷不封签（livefs），把这次 blr 换成 mov x0, #0（同 palera1n KPF）。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff007547d24
OLD, NEW = 0xd63f0100, 0xd2800000    # blr x8 → mov x0, #0


class RootAuth(Patch):
    id = "kc.root_auth"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "跳过根卷认证（系统卷不封签）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("根卷认证调用点变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.root-auth.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
