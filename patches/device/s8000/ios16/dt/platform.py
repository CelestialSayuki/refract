"""原机 iBoot 不会填、16 的内核要的 /chosen 属性：内存范围和 NVRAM 分区。GPIO、I²C、DART 原机的树里已经是新写法。"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path


class Platform(DeviceTreeStep):
    id = "dt.platform"
    note = "内存范围、NVRAM"

    def edit(self, ctx, tree):
        chosen, memory = find_node_by_path(tree, ["chosen"]), ctx.t["device"]["memory"]
        nvram = next(p["length"] for p in chosen if isinstance(p, dict) and p["name"] == "nvram-proxy-data")
        add_prop(chosen, "dram-base", memory["base"], 8)
        add_prop(chosen, "dram-size", memory["size"], 8)
        add_prop(chosen, "nvram-total-size", nvram)
        add_prop(chosen, "nvram-bank-size", nvram)
        add_prop(chosen, "nvram-bank-count", 1)
        add_prop(chosen, "nvram-current-bank", 0)
