"""14.8 的 bluetoothd 里芯片组比较在哪；机型那处由各芯片定（device/<芯片>/ios14/rootfs/bluetooth.py）。"""
from patches.lib.userland import bluetoothd


class Bluetooth(bluetoothd.Bluetooth):
    chipset_site = (0x532d30, 0x238494)
    resign_tool = False
