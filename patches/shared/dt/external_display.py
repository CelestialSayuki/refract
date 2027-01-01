"""15 起 backboardd 启动时数设备树里有几个显示节点，没等齐就等满 30 秒：开机、注销都多黑 30 秒，桌面常来不及应答，被看门狗再杀一次。

12 的设备树里 disp1 是外接显示，但 12 的内核也没有它的驱动，永远等不到。苹果从 15 起在自己的设备树里不把它算作显示节点，这里也一样。
"""
from patches.lib.devicetree import DeviceTreeStep, find_node_by_path


class ExternalDisplay(DeviceTreeStep):
    id = "dt.external_display"
    versions = ("ios15", "ios16", "ios17")
    note = "不再等没有驱动的外接显示（开机、注销少等 30 秒）"

    def edit(self, ctx, tree):
        node = find_node_by_path(tree, ["arm-io", "disp1"])
        if node:
            node[:] = [item for item in node if not (isinstance(item, dict) and item["name"] == "device_type")]
