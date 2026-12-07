"""bluetoothd 认 N56 + 12 原生 BlueTool（实现见 patches/device/n56/ios16/impl/rootfs/bluetoothd.py）。"""
from core.patch import Patch
from patches.device.n56.ios16.impl.rootfs import bluetoothd
from patches.device.n56.ios16.rootfs._common import system


class Bluetoothd(Patch):
    id = "rootfs.bluetoothd"
    layer = "rootfs"
    role = "overlay"
    feature = "bluetooth"
    requires = ("rootfs.base_stream",)
    note = "bluetoothd 认 N56 + 12 原生 BlueTool"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = bluetoothd.build(ctx)
        bluetoothd.deploy(ctx.ssh, system(ctx))
