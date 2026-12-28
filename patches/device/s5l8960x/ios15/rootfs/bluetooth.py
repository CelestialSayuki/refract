"""让 15.8.8 的 bluetoothd 认 J72：做法同 14（ios14/rootfs/bluetoothd.py），偏移不同。

本机 16H88 的 BlueTool 只有 XML entitlements、没有 DER，15 的 AMFI 拒绝执行，所以原样重签一次
（N56 的 15 遇到的是同一个问题）。
N56 的 15 还要让 WCM 的 MWS 配置不下发给 BCM4345（docs/n56/15.md）；BCM4324 是否同样需要没有证据，这里没改。
"""
from pathlib import Path
import shutil
import struct

from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios14.rootfs.bluetooth import NO_MULTI_ADVERTISING
from patches.lib.userland import macho_patch

CHIPSET = 0x5d4450, "94005630427bf66340961950594dfdca", 0x26a000, "68549e52a885a272"
MODEL = 0x5d5724, "8f079bbe2ababe5158d76f2a4cd199e0", 0x2baef4, "686b8e522870a572"    # J97
MULTI_ADVERTISING = 0x4aa24c, *NO_MULTI_ADVERTISING


def edits(ctx):
    product = bytes.fromhex(ctx.t["device"]["product_id"])
    low, high = struct.unpack("<HH", product[16:])
    tail = struct.pack("<2I", 0x52800008 | low << 5, 0x72a00008 | high << 5)       # mov / movk w8
    return [edit for slot, key, end, rest in (CHIPSET, MODEL)
            for edit in ((slot, bytes.fromhex(key), product[:16]), (end, bytes.fromhex(rest), tail))] + [MULTI_ADVERTISING]


def _output(ctx, name):
    path = Path(ctx.wk("bluetooth")) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def build_bluetoothd(ctx):
    output = _output(ctx, "bluetoothd")
    output.write_bytes(macho_patch.edit((Path(ctx.mount_rootfs("j96")) / "usr/sbin/bluetoothd").read_bytes(), edits(ctx), "bluetoothd"))
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)


def build_bluetool(ctx):
    output = _output(ctx, "BlueTool")
    shutil.copyfile(Path(ctx.donor_dir or ctx.mount_rootfs(ctx.native)) / "usr/sbin/BlueTool", output)
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)


class Bluetooth(SourceOverlay):
    id = "rootfs.bluetooth"
    feature = "bluetooth"
    note = "bluetoothd 的 J72 机型与本机 BlueTool"
    items = tuple(SourceItem(source=f"patch:{name}", dest=f"usr/sbin/{dest}", op="copy", depends_on_signing=True,
                             mode=0o755, uid=0, gid=0)
                  for name, dest in (("bluetoothd", "bluetoothd"), ("bluetool", "BlueTool")))

    def patch(self, ctx, name, item):
        return (build_bluetoothd if name == "bluetoothd" else build_bluetool)(ctx)
