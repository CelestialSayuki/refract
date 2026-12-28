"""蓝牙节点 compatible 加 "BLTH"：让 macOS bluetoothd 走 UART。

macOS bluetoothd 的 FindTransportType 按 IOKit 名字匹配选传输方式（marconi-bt → 读 transport-encoding；
"Bluetooth USB Host Controller" → USB；"BLTH"/"USB-Serial (0001)" → UART；AppleBluetoothModule → PCIe；
都没有再比 Mac board-id，缺省 PCIe）。iPad 一个都没有，协议栈按 PCIe 等 AppleConvergedIPCControl 90 秒后
失败重启。名字匹配也比 compatible，追加一项不影响按原名匹配的 iOS 驱动（AppleSimpleUARTSync 等）。
"""
from patches.lib.devicetree import DeviceTreeStep, find_node_by_path, set_compatible

NODE = ["arm-io", "uart3", "bluetooth"]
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
