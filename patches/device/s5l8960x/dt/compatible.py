"""A7 节点的匹配名：14 起 IOAccessoryManager 只按 iap,uart 认，OHCI 驱动只剩 T7000 的名字（寄存器相同）。"""
from patches.lib.devicetree import DeviceTreeStep, find_node_by_path, props, set_compatible, walk


class Compatible(DeviceTreeStep):
    id = "dt.compatible"
    versions = ("ios14", "ios15", "ios16", "ios17")
    note = "配件串口、USB OHCI 节点的匹配名"

    def edit(self, ctx, tree):
        set_compatible(find_node_by_path(tree, ["arm-io", "uart6", "iap"]), "iap,uart")
        ohci = next(n for n in walk(tree) if "usb-ohci,s5l8960x" in str(props(n).get("compatible", "")))
        set_compatible(ohci, "usb-ohci,s5l8960x", "usb-ohci,t7000")
