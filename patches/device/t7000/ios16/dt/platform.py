"""N56 平台元数据；保留 watch-companion（D21 用户态自带 nanoregistryd 等配对守护进程）。"""
from core.patch import Patch
from patches.device.t7000.impl.dt.n56_platform import configure
from patches.device.t7000.ios16.dt._common import edit


class Platform(Patch):
    id = "dt.platform"
    layer = "dt"
    requires = ("dt.base",)
    note = "N56 DRAM、GPIO、DART、NVRAM 与机型配置"

    def apply(self, ctx, art):
        output, ctx.patch_reports[self.id] = edit(
            ctx, "platform", lambda tree: configure(tree, ctx.t["device"], watch=True))
        return output
