"""backboardd 忽略集成接近传感器服务（实现见 patches/ios16/impl/rootfs/backboardd.py）。"""
from core.patch import Patch
from patches.ios16.impl.rootfs import backboardd
from patches.ios16.rootfs._common import system


class Backboardd(Patch):
    id = "rootfs.backboardd"
    layer = "rootfs"
    role = "overlay"
    feature = "touch"
    requires = ("rootfs.base_stream",)
    note = "backboardd 忽略集成接近传感器服务"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = backboardd.build()
        backboardd.deploy(ctx.ssh, system(ctx))
