"""A8 iPhone 的蓝牙：机型借 N66。

15 起还要不让 WCM 的 MWS 配置下发给 BCM4345：开机时 WirelessRadioManagerd 把 LTE 共存参数推给 bluetoothd，借用的 4350C2 分支
会发 HCI 0x0c70 Set MWS Signaling / 0x0c6e Set MWS Channel Parameters，之后 BCM4345 不再上报 LE 广播和 inquiry 结果
（重启 bluetoothd 不会再收到推送，所以重启后能扫到）。12 的 BCM_4345 分支从不发 MWS。WCM 分发器尾调用这四个处理函数，
入口直接返回 1（已处理）。WCI2 两个处理函数发的是芯片会拒绝（status 701）的 VSC，保持原样。
"""
N66 = "f2281db3d48d320762314a16f0b2d337", "a81a8e52888bb572"
HANDLED = bytes.fromhex("20008052c0035fd6")          # mov w0,#1; ret


def without_mws(*sites):
    """MWS 处理函数的入口：Channel Parameters、External Frame Config、Signaling、Scan Freq Table，(文件偏移, 原字节)。"""
    return tuple((offset, bytes.fromhex(before), HANDLED) for offset, before in sites)
