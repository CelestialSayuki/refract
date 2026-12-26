"""Mav7Mav8 基带固件与本机票据：放到 13 查找固件的两处（与 N56 的 rootfs.baseband_compatibility 相同的路径）。

这里只搬文件；共享缓存里的硬件配置见 impl/rootfs/baseband_product.py。运营商配置镜像里自带 iPad 版。
"""
from core.overlay import SourceItem, SourceOverlay

SOURCE = "usr/local/standalone/firmware/Baseband/Mav7Mav8"


class BasebandFirmware(SourceOverlay):
    id = "rootfs.baseband_firmware"
    feature = "baseband"
    note = "本机 Mav7Mav8 基带固件与票据"
    items = tuple(SourceItem(source="device_s1:" + SOURCE, dest=dest, op="copy", depends_on_signing=True)
                  for dest in (SOURCE, "usr/standalone/firmware/Baseband/Mav7Mav8"))
