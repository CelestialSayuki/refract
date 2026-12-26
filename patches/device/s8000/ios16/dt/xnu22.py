"""在 N66 显式选卷之后补齐 XNU 22 的 NVRAM bank 描述并转换卷名。"""
from core.patch import Patch
from patches.device.s8000.impl.dt.boot_volumes import bind_fstab, expected_paths
from patches.device.s8000.impl.dt.n66_platform import chosen_defaults
from ._common import edit


class Xnu22(Patch):
    id = "dt.xnu22"
    layer = "dt"
    requires = ("dt.boot_volumes",)
    note = "补齐 NVRAM bank 信息，将 System 和 Data 卷名改为 disk1sN"

    def apply(self, ctx, art):
        memory = ctx.t["device"]["memory"]

        def configure(tree):
            updates = chosen_defaults(tree, memory, xnu22=True)
            renamed = bind_fstab(tree, expected_paths(ctx.t), previous=expected_paths(ctx.t, legacy=True))
            if renamed:
                updates["volumes"] = renamed
            return updates

        output, ctx.patch_reports[self.id] = edit(ctx, art, "xnu22", configure)
        return output
