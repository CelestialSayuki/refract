"""System16/Data16 的 vol.fs_spec 按槽位绑定。"""
from core.patch import Patch
from patches.device.t7000.impl.dt.boot_volumes import bind_tree
from patches.device.t7000.ios16.dt._common import edit


class BootVolumes(Patch):
    id = "dt.boot_volumes"
    layer = "dt"
    requires = ("dt.base", "dt.platform", "kc.boot_volumes")
    note = "System16/Data16 的 vol.fs_spec"

    def apply(self, ctx, art):
        mounts = ctx.t["mounts"]
        output, ctx.patch_reports[self.id] = edit(
            ctx, "volumes", lambda tree: bind_tree(tree, mounts["system_b"], mounts["data_b"]))
        return output
