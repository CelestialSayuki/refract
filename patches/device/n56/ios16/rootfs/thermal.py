"""thermalmonitord 加回 N56 温控模型（实现见 patches/device/n56/ios16/impl/rootfs/thermal.py）。"""
from core.patch import Patch
from patches.device.n56.ios16.impl.rootfs import thermal
from patches.device.n56.ios16.rootfs._common import system


class Thermal(Patch):
    id = "rootfs.thermal"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "thermalmonitord 加回 N56 温控模型"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = thermal.build()
        thermal.deploy(ctx.ssh, system(ctx))
