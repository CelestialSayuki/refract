"""rootful：System 改读写挂载（KPF 负责根卷 RW 重挂载）。"""
import json
from pathlib import Path

from core.patch import Patch
from core.tools import run
from patches.shared.impl.dt.rootful_data import configure
from patches.lib.devicetree import load_jsonc


class RootfulData(Patch):
    id = "dt.rootful_data"
    layer = "dt"
    feature = "rootful"
    requires = ("dt.base", "kc.palera1n")
    note = "rootful：System rw，Data 保持原生挂载选项"

    def apply(self, ctx, art):
        source, mounts = Path(ctx.wk("DeviceTree.jsonc")), ctx.t["mounts"]
        tree = load_jsonc(source)
        ctx.patch_reports[self.id] = configure(tree, mounts["system_b"], mounts["data_b"], disk="disk1s")
        source.write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n")
        output = ctx.wk("DeviceTree.rootful.raw")
        run([ctx.tool("devicetree-repack"), str(source), output])
        return output
