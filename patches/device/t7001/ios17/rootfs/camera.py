"""15.8.8 的 H6ISP 相机插件派生进 17。iPad 6 的缓存只有 H9ISP，17 的 CMCapture（478.3）仍按 AppleH6CamIn 服务
dlopen /System/Library/MediaCapture/H6ISP.mediacapture；16 的缓存里自带这个插件，不用搬。

做法同 N56 的 16（system/ios16/rootfs/camera.py，插件来自同一份 15.8.8 缓存，改字也相同）。插件导入的符号 17 都有；
设备、流、处理会话类表版本（1/2/1）和 17 的 H9ISP 一致。插件读的 adc-athena.bin.gz 在机型文件步骤里拷。没上机。
"""
from core.patch import Patch
from patches.system.ios16.rootfs import camera
from patches.system.ios16.rootfs.common import native, put, recorded, source, system


class Camera(Patch):
    id = "rootfs.camera"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "15.8.8 的 H6ISP 插件"

    def signing_inputs(self, ctx):
        return recorded(ctx, "camera")

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = camera.build_plugin(src, native(ctx), camera.LIBRARIES[:1])
        put(ctx.ssh, camera._local(src, camera.LIBRARY), system(ctx) + camera.LIBRARY)
