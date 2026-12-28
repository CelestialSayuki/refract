"""与 J72 的 13 相同，只有加载程序要重签：12.5.8 的签名只有 XML entitlements、没有 DER，15 的 AMFI 拒绝执行
（崩溃报告写的是 EXEC、Bad Mach-O，每 10 秒一次；蓝牙也在等 Wi-Fi 节点，跟着不可用）。"""
from copy import copy
from pathlib import Path
import shutil

from patches.device.s5l8960x.ios13.rootfs.mrm import WIFI_LOADER
from patches.device.s5l8960x.rootfs import wifi_firmware
from patches.lib.userland import macho_patch


def build_loader(ctx):
    output = Path(ctx.wk("wifi")) / Path(WIFI_LOADER).name
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(ctx.mount_rootfs(ctx.native)) / WIFI_LOADER, output)
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)


def _signed(item):
    if item.dest == WIFI_LOADER:
        item = copy(item)
        item.source = "patch:loader"
    return item


class WifiFirmware(wifi_firmware.WifiFirmware):
    id = "rootfs.wifi_firmware"
    versions = ()
    items = tuple(map(_signed, wifi_firmware.WifiFirmware.items))

    def patch(self, ctx, name, item):
        return build_loader(ctx)
