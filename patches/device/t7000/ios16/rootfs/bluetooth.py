"""16.7.16 的 bluetoothd 认本机，原因见 device/t7000/rootfs/bluetooth.py。"""
from patches.device.t7000.rootfs.bluetooth import N66, without_mws
from patches.system.ios16.rootfs import bluetooth


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = N66, (0x67b294, 0x2fbda8)
    edits = without_mws((0x5ca470, "ff4301d1f65702a9"), (0x5ca5f4, "ff0303d1f85f08a9"), (0x5ca898, "ff0301d1f44f02a9"), (0x5cb164, "ff4302d1f85f05a9"))
