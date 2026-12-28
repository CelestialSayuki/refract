"""15.8.8 的 bluetoothd 认本机，原因见 device/s5l8960x/rootfs/bluetooth.py。"""
from patches.device.s5l8960x.rootfs.bluetooth import J97, NO_MULTI_ADVERTISING
from patches.system.ios15.rootfs import bluetooth


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = J97, (0x5d5724, 0x2baef4)
    edits = ((0x4aa24c, *NO_MULTI_ADVERTISING),)
