"""N61 原生设备树 + N66 15.8.8 文件系统节点（底料来自本机 12.5.8 / N61 donor 快照）。"""
from pathlib import Path

from core.patch import Patch
from patches.device.t7000.impl.dt.dt_patch import patch_native


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "N61 设备树 + N66 15.8.8 文件系统节点"

    def apply(self, ctx, art=None):
        output = Path(ctx.wk("DeviceTree.raw"))
        patch_native(Path(ctx.donor("n61_dt")), Path(ctx.donor("n66_dt")),
                     Path(ctx.wk("DeviceTree.jsonc")), output, ctx.tool("devicetree-repack"),
                     model="N61")
        return str(output)
