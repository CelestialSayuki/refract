"""原机 iBoot 不会填、新内核要的属性（实现在 shared/dt/platform.py）。"""
from core.patch import Patch
from patches.lib.devicetree import edit
from patches.shared.dt.platform import configure


class Platform(Patch):
    id = "dt.platform"
    layer = "dt"
    versions = ("ios14", "ios15", "ios16")
    requires = ("dt.base",)
    note = "内存范围、GPIO、DART、NVRAM"

    def apply(self, ctx, art):
        output, ctx.patch_reports[self.id] = edit(
            ctx, "platform", lambda tree: configure(tree, ctx.t["device"], int(ctx.t["version"][3:])))
        return output
