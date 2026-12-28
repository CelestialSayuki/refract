"""卷表的 System/Data 写明卷号，内核照它挂（kc.boot_volumes）。"""
from core.patch import Patch
from patches.lib.devicetree import edit
from patches.shared.dt.boot_volumes import bind_tree


class BootVolumes(Patch):
    id = "dt.boot_volumes"
    layer = "dt"
    versions = ("ios14", "ios15", "ios16")
    requires = ("dt.base", "dt.platform", "kc.boot_volumes")
    note = "System/Data 的 vol.fs_spec"

    def apply(self, ctx, art):
        mounts = ctx.t["mounts"]
        output, ctx.patch_reports[self.id] = edit(
            ctx, "volumes", lambda tree: bind_tree(tree, mounts["system_b"], mounts["data_b"]))
        return output
