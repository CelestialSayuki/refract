"""15 H6ISP/HDR/SIS 插件 + N56 能力表（实现见 patches/device/t7000/ios16/impl/rootfs/camera.py）。"""
import hashlib

from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import camera
from patches.device.t7000.ios16.impl.rootfs.common import device_model
from patches.device.t7000.ios16.rootfs._common import system


class Camera(Patch):
    id = "rootfs.camera"
    layer = "rootfs"
    role = "overlay"
    feature = "camera"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.dyld_cache",)
    note = "15 H6ISP/HDR/SIS 插件 + N56 能力表"
    # 能力表目录按机型不同（N56/N61），改了路径配置断点就失效，补丁自动重做。
    checkpoint_version = hashlib.sha256(
        repr(sorted(camera.CONFIG_BY_MODEL.items()) +
             sorted(camera.NATIVE_BY_MODEL.items())).encode()).hexdigest()[:16]

    def apply(self, ctx, art=None):
        model = device_model(ctx)
        ctx.patch_reports[self.id] = camera.build_plugin()
        camera.deploy(ctx, ctx.ssh, system(ctx), model)
