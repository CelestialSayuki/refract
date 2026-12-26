"""N66 的原机内存参数叠加在 D21 的 iOS 16 服务表上。"""
from core.patch import Patch
from patches.device.s8000.impl.rootfs.jetsam import update_jetsam
from ..impl.rootfs import cryptexes


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.model_files",)
    checkpoint_version = 2
    note = "保留 N66 机型信息、内存水位和 WebContent 上限"

    def apply(self, ctx, art=None):
        cryptexes.check_mount(ctx)
        update_jetsam(ctx)
        ctx.patch_reports[self.id] = {"model": "N66", "base": "D21"}
