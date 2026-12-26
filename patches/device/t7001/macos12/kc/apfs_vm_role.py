"""APFS（15.8.8）建卷时 apfs_is_volume_role_allowed 拒绝 VM 角色（0x8）："Volume role 0x8 is not
supported in container"。macOS 开机 apfs_boot_util 在容器里没有 VM 卷就新建一个，失败则 mount-phase-1 退出。

role≤0xbf 时按 1<<(role-4) 查掩码 0x1000000010001001（4/0x10/0x20/0x40）；movk 低 16 位加上 bit4 放行 0x8。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff0067a5aa8
OLD, NEW = 0xf2820029, 0xf2820229    # movk x9, #0x1001 → #0x1011


class ApfsVmRole(Patch):
    id = "kc.apfs_vm_role"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "允许建 VM 角色卷"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("APFS 卷角色掩码位置变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.apfs-vm-role.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
