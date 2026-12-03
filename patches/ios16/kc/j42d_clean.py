"""tvOS 16.6 J42d 内核与 KPlooshFinder 启动补丁。"""
from core.patch import Patch


class J42dClean(Patch):
    id = "kc.j42d_clean"
    layer = "kc"
    role = "base"
    note = "tvOS 16.6 J42d 内核与 KPloosh 启动补丁"

    def apply(self, ctx, art=None):
        output = ctx.wk("kc.kplooshed.raw")
        ctx.tools.kplooshfinder(ctx.donor("j42d_raw"), output)
        return output
