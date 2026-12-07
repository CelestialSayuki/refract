"""xnu 22 需要的设备树改动：NVRAM bank 属性，fstab 卷名 disk0s1sN → disk1sN。

APFS 2142 先由 AppleAPFSContainerScheme 合成整盘 AppleAPFSMedia，卷名变成 disk1sN（1934 是 disk0s1sN）。
必须在所有按 disk0s1sN 核对卷号的 dt 步骤之后。
"""
from core.patch import Patch
from patches.device.n56.impl.dt.dt_patch import add_prop, find_node_by_path
from patches.device.n56.ios16.dt._common import edit


def configure(tree):
    chosen = find_node_by_path(tree["device-tree"], ["chosen"])
    add_prop(chosen, "nvram-bank-count", 1, 4, 1)
    add_prop(chosen, "nvram-current-bank", 0, 4, 1)
    renamed = []

    def walk(node):  # 节点是 list：dict 为属性，list 为子节点
        for item in node:
            if isinstance(item, list):
                walk(item)
            elif item.get("name") == "vol.fs_spec" and str(item.get("value", "")).startswith("/dev/disk0s1s"):
                item["value"] = "/dev/disk1s" + item["value"][len("/dev/disk0s1s"):]
                item["length"] = len(item["value"]) + 1
                renamed.append(item["value"])
    walk(tree["device-tree"])
    return dict(volumes=renamed)


class Xnu22(Patch):
    id = "dt.xnu22"
    layer = "dt"
    requires = ("dt.boot_volumes",)
    after = ("dt.boot_volumes", "dt.rootful_data")
    note = "NVRAM bank 属性；fstab 卷名改 disk1sN"

    def apply(self, ctx, art):
        output, ctx.patch_reports[self.id] = edit(ctx, "xnu22", configure)
        return output
