"""原机 iPadOS 15.8.8 内核与通用启动补丁。"""
from core.patch import Patch


class KcBase(Patch):
    id = "kc.base"
    layer = "kc"
    role = "base"
    note = "原机 15.8.8 内核与 KPloosh 启动补丁"

    def apply(self, ctx, art=None):
        source = ctx.derived("j81_kernel")
        raw = ctx.wk("kc.stock.raw")
        output = ctx.wk("kc.base.raw")
        ctx.tools.img4_extract(source, raw)
        ctx.tools.kplooshfinder(raw, output)
        return output
