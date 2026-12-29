"""蓝牙节点（/arm-io/uart1/bluetooth）compatible 加 "BLTH"：让 macOS bluetoothd 走 UART。"""
from patches.lib.devicetree import DeviceTreeStep, find_node_by_path, set_compatible

NODE = ["arm-io", "uart1", "bluetooth"]
COMPATIBLE = ("bluetooth,n88", "BLTH")


class BluetoothUART(DeviceTreeStep):
    id = "dt.bluetooth_uart"
    feature = "macos"
    note = "蓝牙节点 compatible 加 BLTH（macOS bluetoothd 走 UART）"

    def edit(self, ctx, tree):
        node = find_node_by_path(tree, NODE)
        if node is None:
            raise ValueError("DeviceTree 缺少 /" + "/".join(NODE))
        set_compatible(node, *COMPATIBLE)
