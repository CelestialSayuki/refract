"""locationd + CLOscar（实现见 patches/device/t7000/ios16/impl/rootfs/motion.py）。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import motion
from patches.device.t7000.ios16.rootfs._common import system


class Motion(Patch):
    id = "rootfs.motion"
    layer = "rootfs"
    role = "overlay"
    feature = "motion"
    requires = ("rootfs.base_stream",)
    note = "locationd + CLOscar"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = motion.build()
        motion.deploy(ctx.ssh, system(ctx))
