"""13 的 ABM 直接读系统卷上的基带固件，不用放进 Preboot。"""
from patches.shared.rootfs import baseband_firmware


class BasebandFirmware(baseband_firmware.BasebandFirmware):
    id = "rootfs.baseband_firmware"
    preboot = False
