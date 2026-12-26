"""沿用 J71s 的 AppleH6CameraInterface，安装 A9 相机用户态。"""
from core import log
from core.patch import Patch
from ..impl.rootfs import camera


class Camera(Patch):
    id = camera.PATCH_ID
    layer = "rootfs"
    role = "overlay"
    feature = "camera"
    requires = ("rootfs.n66_resources",)
    after = ("rootfs.n66_agx",)
    checkpoint_version = 1
    note = "N66 H6ISP、Poseidon 校准、视频处理器和 AVGestalt 能力表"

    def apply(self, ctx, art=None):
        report = camera.deploy(ctx)
        ctx.patch_reports[self.id] = report
        log.log(f"已核对 N66 相机，补齐 {len(report['added'])} 项，更新 {len(report['updated'])} 个子缓存")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)
