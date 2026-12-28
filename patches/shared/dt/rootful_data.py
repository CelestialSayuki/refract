"""rootful：System 卷改读写挂载，Data 照旧；根卷由 KPF 重新挂成读写，不另建卷。"""
from core.patch import Patch
from patches.lib.devicetree import add_prop, edit, find_node_by_path


def configure(tree, system, data):
    if min(system, data) < 1 or system == data:
        raise ValueError("rootful 需要两个不同的卷")
    fstab = find_node_by_path(tree["device-tree"], ["filesystems", "fstab"])
    entries = [e for e in fstab if isinstance(e, list) and any(
        isinstance(p, dict) and p.get("name") == "vol.fs_name" and p.get("value") == "System" for p in e)]
    if len(entries) != 1:
        raise ValueError("卷表里的 System 条目不是一条")
    entry = entries[0]
    props = {p["name"]: p for p in entry if isinstance(p, dict)}
    device = props.get("vol.fs_spec", {}).get("value")
    if device not in (f"/dev/disk0s1s{system}", f"/dev/disk1s{system}"):       # 16 起叫 disk1sN
        raise ValueError(f"System 条目没有绑到 s{system}：{device}")
    add_prop(entry, "vol.fs_type", "rw", 3, 3)
    before = props.get("vol.fs_mntopts", {}).get("value", "") or ""
    after = ",".join(t for t in before.split(",") if t and t not in ("ro", "nosuid"))
    add_prop(entry, "vol.fs_mntopts", after, len(after.encode()) + 1, 3)
    return dict(system=device, mountopts=[before, after])


class RootfulData(Patch):
    id = "dt.rootful_data"
    layer = "dt"
    feature = "rootful"
    versions = ("ios15", "ios16")
    requires = ("dt.base", "kc.palera1n")
    after = ("dt.boot_volumes",)
    note = "rootful：System 读写挂载，Data 保持原样"

    def apply(self, ctx, art):
        mounts = ctx.t["mounts"]
        output, ctx.patch_reports[self.id] = edit(ctx, "rootful", lambda tree: configure(tree, mounts["system_b"], mounts["data_b"]))
        return output
