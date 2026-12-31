"""卷表的 System / Data 写明卷号，卷名是 macOS 的 disk1sN。

单卷安装时 System 和 Data 是同一个卷：只写 System，Data 条目不写卷号（shared/dt/boot_volumes 要求两个不同的卷，不能直接用）。
"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, props


class BootVolumes(DeviceTreeStep):
    id = "dt.boot_volumes"
    feature = "macos"
    note = "System/Data 的 vol.fs_spec（disk1sN，支持单卷）"

    def edit(self, ctx, tree):
        mounts = ctx.t["mounts"]
        system, data = mounts.get("system_b"), mounts.get("data_b")
        # slots 即使在单卷安装时也保留两个不同的编号。第二个号可能还是原机的加密 Data。
        single = ctx.t.get("volumes", {}).get("single_volume")
        slices = {"System": system, "Data": None if single or data == system else data}
        found = {}
        for entry in find_node_by_path(tree, ["filesystems", "fstab"]):
            name = props(entry).get("vol.fs_name") if isinstance(entry, list) else None
            if slices.get(name):
                spec = found[name] = f"/dev/{ctx.t['root_device']}{slices[name]}"
                add_prop(entry, "vol.fs_spec", spec, len(spec) + 1)
        return found
