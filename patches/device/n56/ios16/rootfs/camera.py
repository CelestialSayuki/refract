"""15 H6ISP/HDR/SIS 插件 + N56 能力表（实现见 patches/device/n56/ios16/impl/rootfs/camera.py）。"""
from core.patch import Patch
from patches.device.n56.ios16.impl.rootfs import camera
from patches.device.n56.ios16.rootfs._common import system


class Camera(Patch):
    id = "rootfs.camera"
    layer = "rootfs"
    role = "overlay"
    feature = "camera"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.dyld_cache",)
    note = "15 H6ISP/HDR/SIS 插件 + N56 能力表"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = camera.build_plugin()
        camera.deploy(ctx, ctx.ssh, system(ctx))
