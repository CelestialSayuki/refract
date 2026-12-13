"""N56 原生设备树 + N66 15.8.8 文件系统节点（与 15 相同的底料）。"""
from pathlib import Path

from core.patch import Patch
from patches.device.t7000.impl.dt.dt_patch import patch_native


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "N56 设备树 + N66 15.8.8 文件系统节点"

    def apply(self, ctx, art=None):
        output = Path(ctx.wk("DeviceTree.raw"))
        patch_native(Path(ctx.donor("n56_dt")), Path(ctx.donor("n66_dt")),
                     Path(ctx.wk("DeviceTree.jsonc")), output, ctx.tool("devicetree-repack"))
        return str(output)
