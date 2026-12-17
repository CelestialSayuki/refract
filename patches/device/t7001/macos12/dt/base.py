"""原机 iPadOS 15.8.8 设备树，原样。"""
from core.patch import Patch


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机 15.8.8 设备树"

    def apply(self, ctx, art=None):
        source = ctx.derived("j81_dt")
        output = ctx.wk("DeviceTree.raw")
        ctx.tools.img4_extract(source, output)
        return output
