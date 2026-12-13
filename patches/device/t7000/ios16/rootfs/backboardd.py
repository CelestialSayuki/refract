"""backboardd 忽略集成接近传感器服务（实现见 patches/device/t7000/ios16/impl/rootfs/backboardd.py）。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import backboardd
from patches.device.t7000.ios16.rootfs._common import system


class Backboardd(Patch):
    id = "rootfs.backboardd"
    layer = "rootfs"
    role = "overlay"
    feature = "touch"
    requires = ("rootfs.base_stream",)
    note = "backboardd 忽略集成接近传感器服务；接近检测照 12 发 InputDetectionMode"
    checkpoint_version = "input-detection-v1"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = backboardd.build()
        backboardd.deploy(ctx.ssh, system(ctx))
