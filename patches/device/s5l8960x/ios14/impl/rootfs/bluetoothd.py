"""让 14.8 的 bluetoothd 认 J72：做法与 N56 的 14 相同，把两处现役机型的比较换成 J72 的 product-id。

芯片组借 BCM_4350C2（N56 的 BCM4345 也借它，已上机），机型借同为蜂窝版 iPad 的 J97。
14 的 bluetoothd 已经没有 BCM_4324 这一类。J72 的 BCM4324B5 不认多路广播的初始化命令（0x148），只回一个错误码，
14 接着读下一字节就断言退出；让它走自带的“不做多路广播”分支。
固件由 BlueTool 下载，14.8 的不含 BCM4324B5，换本机 16H88 的。
"""
from pathlib import Path
import struct

from patches.lib.userland import macho_patch

PRODUCT = bytes.fromhex("c2558dbe6773c46dc78f8f7e424baf1a6699b6cf")            # J72 设备树 /product 的 product-id
CHIPSET = 0x532d30, "94005630427bf66340961950594dfdca", 0x238494, "68549e52a885a272"
MODEL = 0x533de4, "8f079bbe2ababe5158d76f2a4cd199e0", 0x27bb44, "686b8e522870a572"    # J97

NO_MULTI_ADVERTISING = struct.pack("<I", 0x1a9f17e2), struct.pack("<I", 0x52800002)      # cset w2, eq → mov w2, #0
MULTI_ADVERTISING = 0x41fef0, *NO_MULTI_ADVERTISING


def edits():
    low, high = struct.unpack("<HH", PRODUCT[16:])
    tail = struct.pack("<2I", 0x52800008 | low << 5, 0x72a00008 | high << 5)       # mov / movk w8
    return [edit for slot, key, end, rest in (CHIPSET, MODEL)
            for edit in ((slot, bytes.fromhex(key), PRODUCT[:16]), (end, bytes.fromhex(rest), tail))] + [MULTI_ADVERTISING]


def build_bluetoothd(ctx):
    output = Path(ctx.wk("bluetooth")) / "bluetoothd"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(macho_patch.edit((Path(ctx.mount_rootfs("j96")) / "usr/sbin/bluetoothd").read_bytes(), edits(), "bluetoothd"))
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)
