"""原机 iPadOS 15.8.8 设备树，原样。"""
import json
from pathlib import Path

from core.patch import Patch
from patches.lib import devicetree


class Base(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机 15.8.8 设备树"

    def apply(self, ctx, art=None):
        output = ctx.wk("DeviceTree.raw")
        ctx.tools.img4_extract(ctx.derived(ctx.t["device"]["id"] + "_dt"), output)
        Path(ctx.wk("DeviceTree.jsonc")).write_text(
            json.dumps(devicetree.parse(Path(output).read_bytes()), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return output
