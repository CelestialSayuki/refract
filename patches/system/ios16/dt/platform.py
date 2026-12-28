"""16 起内核还要的设备树属性：NVRAM 有几个分区、现在用哪个。其余同 15。"""
from patches.lib.devicetree import add_prop, find_node_by_path
from patches.system.ios15.dt import platform


class Platform(platform.Platform):
    id = "dt.platform"

    def edit(self, ctx, tree):
        super().edit(ctx, tree)
        chosen = find_node_by_path(tree, ["chosen"])
        add_prop(chosen, "nvram-bank-count", 1, 4, 1)
        add_prop(chosen, "nvram-current-bank", 0, 4, 1)
