"""BCM4324（4324b5）Wi-Fi 固件与它的加载程序：13.7 的 iPad 镜像只有 C-4350 和只认 C-4350 的 wifiFirmwareLoader。

12.5.8 的 J72 由 wifiFirmwareLoaderLegacy 给 AppleBCMWLANCoreLegacy 送固件；没有它，驱动停在等固件，wifid 报
Setup is not completed，设置里没有 Wi-Fi 开关。启动项由 rootfs/mrm.py 换进 launchd 缓存，cdhash 由 trustcache.py 加。
"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios13.rootfs.mrm import WIFI_LOADER, WIFI_LOADER_PLIST

DIRECTORY = "usr/share/firmware/wifi/4324b5"


class WifiFirmware(SourceOverlay):
    id = "rootfs.wifi_firmware"
    versions = ("ios13", "ios14")
    feature = "wifi"
    note = "本机 4324b5 Wi-Fi 固件目录与 12.5.8 的 wifiFirmwareLoaderLegacy"
    items = (
        SourceItem(source="device_s1:" + DIRECTORY, dest=DIRECTORY, op="copy", depends_on_signing=True),
        SourceItem(source="ipsw:native:" + WIFI_LOADER, dest=WIFI_LOADER, op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
        SourceItem(source="ipsw:native:" + WIFI_LOADER_PLIST, dest=WIFI_LOADER_PLIST, op="copy",
                   depends_on_signing=True, mode=0o644, uid=0, gid=0),
    )
