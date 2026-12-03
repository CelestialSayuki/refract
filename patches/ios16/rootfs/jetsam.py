"""N56 jetsam 表补入 iOS 16 新键（PosterKit/Angel 等），壁纸扩展不再被按极小上限杀掉。"""
from core.patch import Patch
from patches.ios16.impl.rootfs import jetsam
from patches.ios16.rootfs._common import system


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.n56_model_files",)
    after = ("rootfs.n56_model_files",)
    note = "N56 jetsam 表补 D21 新增条目"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = dict(added=jetsam.apply(ctx.ssh, system(ctx)))
