"""BCM4324（4324b5）Wi-Fi 固件与它的加载程序：13 起的 iPad 镜像只有 C-4350 和只认 C-4350 的 wifiFirmwareLoader。

12.5.8 由 wifiFirmwareLoaderLegacy 给 AppleBCMWLANCoreLegacy 送固件；没有它，驱动停在等固件，wifid 报
Setup is not completed，设置里没有 Wi-Fi 开关。两个加载程序匹配同一个驱动对象，任务缓存里只留旧的那个。
"""
from pathlib import Path
import plistlib
import shutil

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

DIRECTORY = "usr/share/firmware/wifi/4324b5"
LOADER = "usr/libexec/wifiFirmwareLoaderLegacy"
LOADER_PLIST = "System/Library/LaunchDaemons/com.apple.wifiFirmwareLoaderLegacy.plist"
STOCK_LOADER = "/System/Library/LaunchDaemons/com.apple.wifiFirmwareLoader.plist"


class WifiFirmware(SourceOverlay):
    id = "rootfs.wifi_firmware"
    versions = ("ios13", "ios14", "ios15")
    feature = "wifi"
    note = "本机 4324b5 Wi-Fi 固件目录与 12.5.8 的 wifiFirmwareLoaderLegacy"
    items = (
        SourceItem(source="device_s1:" + DIRECTORY, dest=DIRECTORY, op="copy", depends_on_signing=False),
        SourceItem(source="patch:loader", dest=LOADER, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
        SourceItem(source="ipsw:native:" + LOADER_PLIST, dest=LOADER_PLIST, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("wifi")) / Path(LOADER).name
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(ctx.mount_rootfs(ctx.native)) / LOADER, output)
        if ctx.t["version"] not in ("ios13", "ios14"):
            # 12.5.8 的签名只有 XML entitlements、没有 DER，15 的 AMFI 拒绝执行（崩溃报告写的是 EXEC、Bad Mach-O，
            # 每 10 秒一次；蓝牙也在等 Wi-Fi 节点，跟着不可用）；重签会补出 DER
            macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def launchd_edit(self, ctx, cache):
        daemons = cache["LaunchDaemons"]
        del daemons[STOCK_LOADER]
        daemons["/" + LOADER_PLIST] = plistlib.loads((Path(ctx.mount_rootfs(ctx.native)) / LOADER_PLIST).read_bytes())
