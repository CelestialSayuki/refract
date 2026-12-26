"""N66AP 的 DRAM 和 NVRAM 代理区初值。"""
from core.patch import Patch
from patches.device.s8000.impl.dt.n66_platform import chosen_defaults
from ._common import edit


class Platform(Patch):
    id = "dt.platform"
    layer = "dt"
    requires = ("dt.base",)
    note = "补齐 N66AP 的 64 位 DRAM 地址、容量和 NVRAM 代理区大小"

    def apply(self, ctx, art):
        memory = ctx.t["device"]["memory"]
        output, ctx.patch_reports[self.id] = edit(
            ctx, art, "platform", lambda tree: chosen_defaults(tree, memory))
        return output
