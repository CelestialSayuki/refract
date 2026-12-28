"""A7 iPad 的蓝牙：机型借同为 iPad 的 J97。

BCM4324B5 不认多路广播的初始化命令（0x148），只回一个错误码，14 起接着读下一字节就断言退出；让它走自带的“不做多路广播”分支。
A8 iPhone 的 15 还要让 WCM 的 MWS 配置不下发（docs/n56/15.md）；BCM4324 是否同样需要没有证据，这里没改。
"""
import struct

from patches.lib.userland import bluetoothd

NO_MULTI_ADVERTISING = struct.pack("<I", 0x1a9f17e2), struct.pack("<I", 0x52800002)      # cset w2, eq → mov w2, #0


class Bluetooth(bluetoothd.Bluetooth):
    id = "rootfs.bluetooth"
    versions = ("ios14", "ios15")
    model = bluetoothd.J97
    model_sites = {"ios14": (0x533de4, 0x27bb44), "ios15": (0x5d5724, 0x2baef4)}
    edits = {"ios14": ((0x41fef0, *NO_MULTI_ADVERTISING),), "ios15": ((0x4aa24c, *NO_MULTI_ADVERTISING),)}
