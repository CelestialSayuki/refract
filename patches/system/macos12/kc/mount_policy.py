"""放行 macOS 的 /System/Volumes 挂载：MAC 框架的 mac_mount_check_mount / mac_mount_check_mount_late 直接返回 0。"""
import struct

from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

RET0 = struct.pack("<II", 0x52800000, 0xD65F03C0)               # mov w0, #0; ret


class MountPolicy(KernelStep):
    id = "kc.mount_policy"
    feature = "macos"
    note = "放行 macOS 的 /System/Volumes 挂载（MAC 挂载检查返回 0）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        for va, old in _sites.load(ctx, "MOUNT_POLICY"):
            off = kernel.offset(va, len(old))
            if bytes(data[off:off + len(old)]) != old:
                raise ValueError(f"MAC 挂载检查入口变化 {va:#x}")
            data[off:off + len(RET0)] = RET0
