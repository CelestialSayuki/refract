"""tvOS 16.6 J42d 内核与 KPlooshFinder 启动补丁。"""
from core.patch import Patch


class KcBase(Patch):
    id = "kc.base"
    layer = "kc"
    role = "base"
    note = "tvOS 16.6 J42d 内核与 KPloosh 启动补丁"

    def apply(self, ctx, art=None):
        output = ctx.wk("kc.base.raw")
        ctx.tools.kplooshfinder(ctx.donor("j42d_raw"), output)
        return output
