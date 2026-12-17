"""APFS（15.8.8）挂 role=Data 且未加密的卷时 panic("unencrypted data volume is not allowed")。

apfs_vfsop_mount：role==0x40 后 tbz 卷 flags bit0（未加密）跳过，否则落到 panic。
macOS 的 Data 不加密，把 tbz 改成无条件 b。ramdisk 是同一个内核，SSHRD 生成时也打（devices/j81 的 ramdisk.kernel_patch）。
"""
import struct

from core.patch import Patch
from patches.lib.kernel import Kernel

SITE, TARGET = 0xfffffff006760cb4, 0xfffffff0067608e8
OLD = 0x3607e1a8                     # tbz w8, #0, TARGET
NEW = 0x14000000 | (((TARGET - SITE) >> 2) & 0x3ffffff)


class ApfsUnenc(Patch):
    id = "kc.apfs_unenc"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "允许未加密 Data 卷"

    def apply(self, ctx, art):
        out = ctx.wk("kc.apfs-unenc.raw")
        patch(art, out)
        return out


def patch(src, dest):
    kernel = Kernel(src)
    data = bytearray(kernel.data)
    off = kernel.offset(SITE, 4)
    if struct.unpack_from("<I", data, off)[0] != OLD:
        raise ValueError("APFS 未加密 Data 检查点变化")
    struct.pack_into("<I", data, off, NEW)
    with open(dest, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    import sys
    patch(sys.argv[1], sys.argv[1])
