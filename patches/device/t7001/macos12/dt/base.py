"""原机 iPadOS 15.8.8 设备树，原样。"""
from pathlib import Path

from core.patch import Patch
from core.tools import run


class Base(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机 15.8.8 设备树"

    def apply(self, ctx, art=None):
        output = ctx.wk("DeviceTree.raw")
        ctx.tools.img4_extract(ctx.derived("j81_dt"), output)
        Path(ctx.wk("DeviceTree.jsonc")).write_bytes(run([ctx.tool("devicetree-parse"), output]).stdout)
        return output
