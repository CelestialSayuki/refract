"""15.8.8 的 bluetoothd 认本机，原因见 device/t7000/rootfs/bluetooth.py。"""
from patches.device.t7000.rootfs.bluetooth import N66, without_mws
from patches.system.ios15.rootfs import bluetooth


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = N66, (0x5d52ec, 0x2ba408)
    edits = without_mws((0x5468bc, "ff0301d1f65701a9"), (0x546a38, "ffc302d1f85f07a9"), (0x546cbc, "ff0301d1f44f02a9"), (0x547598, "ff4302d1f85f05a9"))
