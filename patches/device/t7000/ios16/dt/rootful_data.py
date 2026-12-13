"""rootful：System16 条目改读写挂载（与 15 相同；KPF 负责根卷 RW 重挂载）。"""
from core.patch import Patch
from patches.device.t7000.impl.dt.rootful_data import configure
from patches.device.t7000.ios16.dt._common import edit


class RootfulData(Patch):
    id = "dt.rootful_data"
    layer = "dt"
    feature = "rootful"
    requires = ("dt.boot_volumes", "kc.palera1n")
    after = ("dt.boot_volumes",)
    note = "rootful：System16 rw，Data16 保持原生挂载选项"

    def apply(self, ctx, art):
        mounts = ctx.t["mounts"]
        output, ctx.patch_reports[self.id] = edit(
            ctx, "rootful", lambda tree: configure(tree, mounts["system_b"], mounts["data_b"]))
        return output
