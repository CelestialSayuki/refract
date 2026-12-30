"""蓝牙节点 compatible 加 "BLTH"：让 macOS bluetoothd 走 UART。

macOS bluetoothd 的 FindTransportType 按 IOKit 名字匹配选传输方式（marconi-bt → 读 transport-encoding；
"Bluetooth USB Host Controller" → USB；"BLTH"/"USB-Serial (0001)" → UART；AppleBluetoothModule → PCIe；
都没有再比 Mac board-id，缺省 PCIe）。iPad 一个都没有，协议栈按 PCIe 等 AppleConvergedIPCControl 90 秒后
失败重启。名字匹配也比 compatible，追加一项不影响按原名匹配的 iOS 驱动（AppleSimpleUARTSync 等）。
"""
from patches.lib.devicetree import DeviceTreeStep, find_node_by_path, props, set_compatible
from patches.lib.model import hw

COMPATIBLE = ("bluetooth,n88", "BLTH")


class BluetoothUART(DeviceTreeStep):
    id = "dt.bluetooth_uart"
    feature = "macos"
    note = "蓝牙节点 compatible 加 BLTH（macOS bluetoothd 走 UART）"

    def edit(self, ctx, tree):
        path = ["arm-io", hw(ctx)["bluetooth_uart"], "bluetooth"]
        node = find_node_by_path(tree, path)
        if node is None or props(node)["compatible"] != COMPATIBLE[0]:
            raise ValueError("DeviceTree 里 /" + "/".join(path) + f" 没有或不是 {COMPATIBLE[0]}")
        set_compatible(node, *COMPATIBLE)
