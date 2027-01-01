from patches.device.s5l8960x.rootfs.bluetooth import J97, NO_MULTI_ADVERTISING
from patches.system.ios17.rootfs import bluetooth


# BlueTool 问 WifiVendor 时只找 AppleOLYHAL，改回找 AppleBCMWLANCore，原因见 device/s5l8960x/ios16/rootfs/bluetooth.py（add x0, x0, #0x325 → #0x379）
WIFI_VENDOR = ((0x1a02058bc, bytes.fromhex("00940c91"), bytes.fromhex("00e40d91")),
               (0x1a0257379, b"failed to fetch w", b"AppleBCMWLANCore\0"))


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = J97, (0x7277c8, 0x62ee8)
    edits = ((0x5a4110, *NO_MULTI_ADVERTISING),)

    def cache_edits(self, ctx, cache):
        return WIFI_VENDOR
