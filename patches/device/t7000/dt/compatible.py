"""A8 节点的匹配名：新驱动按这些名字认触摸和 NFC。"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, set_compatible
from patches.lib.model import hw


class Compatible(DeviceTreeStep):
    id = "dt.compatible"
    note = "触摸、NFC 节点的匹配名"

    def edit(self, ctx, tree):
        # 首项是本机的 multi-touch,<机型>（内核里的触摸 personality 匹配它），后面是同类机型
        touch = find_node_by_path(tree, ["arm-io", "spi2", "multi-touch"])
        names = [name for name in (hw(ctx)["touch"], hw(ctx).get("touch_fallback")) if name]
        set_compatible(touch, *names)

        stockholm = find_node_by_path(tree, ["arm-io", "uart3", "stockholm"])
        enable = next((p for p in stockholm if isinstance(p, dict) and p["name"] == "function-enable"), None)
        if enable:
            add_prop(stockholm, "function-enable-gpio", enable["value"], enable["length"], enable["disp"])
        required = "support_wake_stockholm\0support_venable\0support_download_request\0"
        add_prop(stockholm, "required-gpios", required, len(required), 4)
        if int(ctx.t["version"][3:]) >= 15:             # 14 及以前按节点名 stockholm 匹配
            set_compatible(stockholm, "nfc,primary,gpio")
