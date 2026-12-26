"""iOS 沙盒平台策略只允许挂载到 iOS 的位置（/private/var、preboot、factory_mount、
MobileSoftwareUpdate/mnt 等），macOS apfs_boot_util 往 /System/Volumes/{VM,Preboot,Data…} 挂卷得 EPERM。

MAC 层的两个挂载检查（mpo_mount_check_mount 0x2b8、mpo_mount_check_mount_late 0x438，
按 mac_policy_ops 偏移认出）入口直接返回 0。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITES = (
    (0xfffffff00779ffb4, bytes.fromhex("fc6fbaa9fa6701a9")),   # mac_mount_check_mount
    (0xfffffff0077a0250, bytes.fromhex("f85fbca9f65701a9")),   # mac_mount_check_mount_late
)
RET0 = struct.pack("<II", 0x52800000, 0xD65F03C0)               # mov w0, #0; ret


class MountPolicy(Patch):
    id = "kc.mount_policy"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "放行 macOS 的 /System/Volumes 挂载（MAC 挂载检查返回 0）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for va, old in SITES:
            off = kernel.offset(va, 8)
            if bytes(data[off:off + 8]) != old:
                raise ValueError("MAC 挂载检查入口变化")
            data[off:off + 8] = RET0
        out = ctx.wk("kc.mount-policy.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
