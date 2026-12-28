"""A8 iPhone 的蓝牙：机型借 N66。

15 起还要不让 WCM 的 MWS 配置下发给 BCM4345：开机时 WirelessRadioManagerd 把 LTE 共存参数推给 bluetoothd，借用的 4350C2 分支
会发 HCI 0x0c70 Set MWS Signaling / 0x0c6e Set MWS Channel Parameters，之后 BCM4345 不再上报 LE 广播和 inquiry 结果
（重启 bluetoothd 不会再收到推送，所以重启后能扫到）。12 的 BCM_4345 分支从不发 MWS。WCM 分发器尾调用这四个处理函数，
入口直接返回 1（已处理）。WCI2 两个处理函数发的是芯片会拒绝（status 701）的 VSC，保持原样。
"""
from patches.lib.userland import bluetoothd

HANDLED = "20008052c0035fd6"                # mov w0,#1; ret
MWS = {                                     # Channel Parameters、External Frame Config、Signaling、Scan Freq Table
    "ios15": ((0x5468bc, "ff0301d1f65701a9"), (0x546a38, "ffc302d1f85f07a9"), (0x546cbc, "ff0301d1f44f02a9"), (0x547598, "ff4302d1f85f05a9")),
    "ios16": ((0x5ca470, "ff4301d1f65702a9"), (0x5ca5f4, "ff0303d1f85f08a9"), (0x5ca898, "ff0301d1f44f02a9"), (0x5cb164, "ff4302d1f85f05a9")),
}


class Bluetooth(bluetoothd.Bluetooth):
    id = "rootfs.bluetooth"
    versions = ("ios14", "ios15", "ios16")
    model = bluetoothd.N66
    model_sites = {"ios14": (0x533a38, 0x27b1c4), "ios15": (0x5d52ec, 0x2ba408), "ios16": (0x67b294, 0x2fbda8)}
    edits = {version: tuple((offset, bytes.fromhex(before), bytes.fromhex(HANDLED)) for offset, before in sites)
             for version, sites in MWS.items()}
