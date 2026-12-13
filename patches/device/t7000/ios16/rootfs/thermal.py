"""thermalmonitord 加回原机型温控模型（实现见 patches/device/t7000/ios16/impl/rootfs/thermal.py）。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import thermal
from patches.device.t7000.ios16.rootfs._common import system


class Thermal(Patch):
    id = "rootfs.thermal"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "thermalmonitord 加回原机型温控模型（N56/N61 按 list system/device 走）"

    def apply(self, ctx, art=None):
        model = thermal.native_model(ctx)
        ctx.patch_reports[self.id] = thermal.build(model)
        thermal.deploy(ctx.ssh, system(ctx), model)
