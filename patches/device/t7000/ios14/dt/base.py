"""从 N56 原生设备树和 N66 14.8 节点构建 DeviceTree。"""
from pathlib import Path
from core.patch import Patch
from patches.device.t7000.impl.dt.dt_patch import patch_native
from patches.device.t7000.impl.model import device_model


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机/N66 14.8 设备树"

    def apply(self, ctx, art=None):
        ctx.ensure_derived()
        source = Path(ctx.derived_root)
        output = Path(ctx.wk("DeviceTree.raw"))
        patch_native(source / ctx.native / "DeviceTree.jsonc", source / "n66/DeviceTree.jsonc",
                     Path(ctx.wk("DeviceTree.jsonc")), output, ctx.tool("devicetree-repack"),
                     model=device_model(ctx))
        return str(output)
