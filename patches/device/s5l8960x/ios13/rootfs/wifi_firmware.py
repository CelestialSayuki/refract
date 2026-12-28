"""13 的 AMFI 认 12.5.8 的签名，wifiFirmwareLoaderLegacy 原样放进去。"""
from patches.device.s5l8960x.rootfs import wifi_firmware


class WifiFirmware(wifi_firmware.WifiFirmware):
    id = "rootfs.wifi_firmware"
    resign = False
