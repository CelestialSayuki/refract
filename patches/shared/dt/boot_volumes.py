"""卷表的 System/Data 写明卷号（vol.fs_spec）：原机和新装的系统角色相同，只按角色找会挂错卷。

14 起内核照它挂（kc.boot_volumes），13 是 mount 自己读（rootfs.mount_volumes）。xnu 22 的 APFS 先合成整盘，卷名从 disk0s1sN 变成 disk1sN。
"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, props


def validate_slices(system, data):
    if not 1 <= system <= 100 or not 1 <= data <= 100:
        raise ValueError("卷号范围为 s1–s100")
    if system == data:
        raise ValueError("System 和 Data 需要不同的卷号")


def bind_tree(root, system, data, device="disk0s1s"):
    validate_slices(system, data)
    slices, found = {"System": system, "Data": data}, {}
    for entry in find_node_by_path(root, ["filesystems", "fstab"]):
        own = props(entry) if isinstance(entry, list) else {}
        name = own.get("vol.fs_name")
        if name in slices:
            spec = found[name] = f"/dev/{device}{slices[name]}"
        elif own.get("vol.fs_spec"):
            spec = own["vol.fs_spec"].replace("disk0s1s", device)
        else:
            continue
        add_prop(entry, "vol.fs_spec", spec, len(spec) + 1)
    if set(found) != set(slices):
        raise ValueError("DeviceTree fstab 需要 System 和 Data 条目")
    return found


class BootVolumes(DeviceTreeStep):
    id = "dt.boot_volumes"
    versions = ("ios13", "ios14", "ios15", "ios16", "ios17")
    note = "System/Data 的 vol.fs_spec"

    def edit(self, ctx, tree):
        mounts = ctx.t["mounts"]
        return bind_tree(tree, mounts["system_b"], mounts["data_b"], ctx.t.get("root_device", "disk0s1s"))
