"""16 的 PCIe 驱动按 compatible 认三个桥（闪存、Wi-Fi、基带），原机的树里没有这个属性；Wi-Fi 的桥和设备还要标明是板载的。"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, node_name, set_compatible


class Pcie(DeviceTreeStep):
    id = "dt.pcie"
    note = "PCIe 桥的匹配名、Wi-Fi 的板载标记"

    def edit(self, ctx, tree):
        for bridge in find_node_by_path(tree, ["arm-io", "apcie"]):
            if isinstance(bridge, list) and node_name(bridge).startswith("pci-bridge"):
                set_compatible(bridge, "apcie-bridge")
                wlan = find_node_by_path(bridge, ["wlan"])
                for node in (bridge, wlan) if wlan else ():
                    add_prop(node, "built-in", "", 0)
