"""14.8 的 bluetoothd 认本机，原因见 device/s5l8960x/rootfs/bluetooth.py。"""
from patches.device.s5l8960x.rootfs.bluetooth import J97, NO_MULTI_ADVERTISING
from patches.system.ios14.rootfs import bluetooth


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = J97, (0x533de4, 0x27bb44)
    edits = ((0x41fef0, *NO_MULTI_ADVERTISING),)
