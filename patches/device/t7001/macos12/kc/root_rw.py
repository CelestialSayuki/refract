"""根卷改读写：macOS 开机 mount-phase-2（mount -P 2）把未封签的根 update 成读写，
iOS 内核拒绝（EPERM）。照 palera1n KPF 的 rootful 三处：

- __mac_mount：VROOT 且 MNT_ROOTFS 且非只读 → EPERM；ldrb mnt_flag>>8 换成 mov x8, xzr（kpf_mac_mount）
- apfs_vfsop_mount：update 成读写时 vfs_flags & MNT_ROOTFS → "Updating mount to read/write mode is not allowed"；tbnz 去掉
- apfs 挂载：调用者不是 kernproc → "not allowed to mount as root"；cmp x0, x8 → cmp x0, x0（f_apfs_privcheck）
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITES = (
    (0xfffffff00731103c, 0x3941c508, 0xaa1f03e8),   # ldrb w8, [x8, #0x71] → mov x8, xzr
    (0xfffffff00675f690, 0x37700ee0, 0xd503201f),   # tbnz w0, #14, … → nop
    (0xfffffff00675f438, 0xeb08001f, 0xeb00001f),   # cmp x0, x8 → cmp x0, x0
)


class RootRw(Patch):
    id = "kc.root_rw"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "允许根卷 update 成读写（KPF rootful 同款）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for va, old, new in SITES:
            off = kernel.offset(va, 4)
            if struct.unpack_from("<I", data, off)[0] != old:
                raise ValueError("根卷读写检查点变化")
            struct.pack_into("<I", data, off, new)
        out = ctx.wk("kc.root-rw.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
