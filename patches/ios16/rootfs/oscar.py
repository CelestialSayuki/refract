"""oscard 与 M8 固件（实现见 patches/ios16/impl/rootfs/oscar.py）。"""
from core.patch import Patch
from patches.ios16.impl.rootfs import oscar
from patches.ios16.rootfs._common import system


class Oscar(Patch):
    id = "rootfs.oscar"
    layer = "rootfs"
    role = "overlay"
    feature = "motion"
    requires = ("rootfs.base_stream",)
    note = "oscard 与 M8 固件"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = oscar.build()
        oscar.deploy(ctx, ctx.ssh, system(ctx))
