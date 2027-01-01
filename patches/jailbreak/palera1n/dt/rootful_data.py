"""rootful：System 卷改读写挂载，Data 照旧；根卷由 KPF 重新挂成读写，不另建卷。"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, props


def configure(root):
    fstab = find_node_by_path(root, ["filesystems", "fstab"])
    entry, = (e for e in fstab if isinstance(e, list) and props(e).get("vol.fs_name") == "System")
    before = props(entry).get("vol.fs_mntopts") or ""
    after = ",".join(t for t in before.split(",") if t and t not in ("ro", "nosuid"))
    add_prop(entry, "vol.fs_type", "rw", 3)
    add_prop(entry, "vol.fs_mntopts", after, len(after.encode()) + 1)
    return dict(system=props(entry)["vol.fs_spec"], mountopts=[before, after])


class RootfulData(DeviceTreeStep):
    id = "dt.rootful_data"
    feature = "rootful"
    versions = ("ios15", "ios16", "ios17")
    requires = ("dt.base", "kc.palera1n")
    after = ("dt.boot_volumes",)
    note = "rootful：System 读写挂载，Data 保持原样"

    def edit(self, ctx, tree):
        return configure(tree)
