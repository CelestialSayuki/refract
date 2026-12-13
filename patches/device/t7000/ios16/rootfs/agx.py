"""tvOS AGXMetalA8 移植到 iOS 用户态（实现见 patches/device/t7000/ios16/impl/rootfs/agx.py）。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import agx
from patches.device.t7000.ios16.rootfs._common import system


class Agx(Patch):
    id = "rootfs.agx"
    layer = "rootfs"
    role = "overlay"
    feature = "gpu"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.dyld_cache",)
    note = "tvOS AGXMetalA8 移植到 iOS 用户态"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = agx.build(ctx.mount_rootfs("j42d"))
        agx.deploy(ctx.ssh, system(ctx))
