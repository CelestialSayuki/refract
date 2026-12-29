"""背光节点加 force-brightness-control：让 macOS 亮度滑块下发到 AppleARMBacklight。"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path

NODE = ["backlight"]


class BacklightForceControl(DeviceTreeStep):
    id = "dt.backlight_force_control"
    feature = "macos"
    requires = ("dt.bluetooth_uart",)
    note = "背光节点加 force-brightness-control（macOS 亮度滑块生效）"

    def edit(self, ctx, tree):
        node = find_node_by_path(tree, NODE)
        if node is None:
            raise ValueError("DeviceTree 缺少 /" + "/".join(NODE))
        add_prop(node, "force-brightness-control", 1, 4)
