"""14.8 的 bluetoothd 认本机，原因见 device/t7000/rootfs/bluetooth.py。"""
from patches.device.t7000.rootfs.bluetooth import N66
from patches.system.ios14.rootfs import bluetooth


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = N66, (0x533a38, 0x27b1c4)
