"""Build the N56 tree with the iOS 15 N66 filesystem nodes."""
from pathlib import Path

from core.patch import Patch
from patches.device.t7000.impl.dt.dt_patch import patch_native
from patches.device.t7000.impl.model import device_model


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "N56/N66 15.8.8 设备树"

    def apply(self, ctx, art=None):
        ctx.ensure_derived()
        source = Path(ctx.derived_root)
        output = Path(ctx.wk("DeviceTree.raw"))
        patch_native(source / ctx.native / "DeviceTree.jsonc", source / "n66/DeviceTree.jsonc",
                     Path(ctx.wk("DeviceTree.jsonc")), output, ctx.tool("devicetree-repack"),
                     model=device_model(ctx))
        return str(output)
