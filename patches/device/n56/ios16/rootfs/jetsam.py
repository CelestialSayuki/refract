"""N56 jetsam 表改用 D21 的 iOS 16 表为底，只保留 N56 按 1 GB 内存定的几项。"""
from core.patch import Patch
from patches.device.n56.ios16.impl.rootfs import jetsam
from patches.device.n56.ios16.rootfs._common import system


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.n56_model_files",)
    after = ("rootfs.n56_model_files",)
    note = "N56 jetsam 表以 D21 为底"

    def apply(self, ctx, art=None):
        model = ctx.t["device"]["model"].upper().removesuffix("AP")
        ctx.patch_reports[self.id] = dict(model=model,
                                          values=jetsam.apply(ctx.ssh, system(ctx), model))
