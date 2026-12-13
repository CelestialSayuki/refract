"""lsd 声明 AMFI user client（扩展点缓存可读，壁纸扩展可用）（实现见 patches/device/t7000/ios16/impl/rootfs/lsd.py）。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import lsd
from patches.device.t7000.ios16.rootfs._common import system


class Lsd(Patch):
    id = "rootfs.lsd"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "lsd 声明 AMFI user client（扩展点缓存可读，壁纸扩展可用）"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = lsd.build()
        lsd.deploy(ctx.ssh, system(ctx))
