from patches.lib.userland import bluetoothd


class Bluetooth(bluetoothd.Bluetooth):
    chipset_site = (0x725560, 0x31ae80)
