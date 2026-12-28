"""iPhone 6（N61AP）的机型参数。数值来自本机 12.5.8（16H88）固件；标注"未核实"的来自 fork，没有 N61 的 IPSW 可对。"""
NAME = "N61"

WIFI_PREFIX = "tempranillo"

TOUCH_MERGE = "C1F59,1"
# 原生 DT 本来就是 multi-touch,n61，personality 匹配它；写死 n56/j96 会让触控驱动不启动
DT_TOUCH = ("multi-touch,n61", 16, "multi-touch,n61")

# 13 的 CommCenter：TelephonyRadiosGetProduct 对 N61AP 返回 0x1a，表按 product-0x11 索引；
# 把第 9 项（字节 18..20）从未知机型改成已有的 Mav10 分支（未核实）
COMMCENTER_13 = (18, "0102")
MOTION_SHIFT = 4          # 硬件枚举 0x35，紧跟 N56 的 0x34：分派表里后一格（int32）
TELEPHONY_16_READY = True   # A8 共用 Mav10 与整套 product 值；DIAG HSIC 位置沿用 N56（只影响 USB 诊断）
MOTION_16_READY = True

# 法规图：型号对应的那张（A/B）、文件名后缀
REGULATORY = dict(variants={"A1549": "A", "A1586": "B", "A1589": "B"}, suffix="_2only_@2x~iphone.png")

THERMAL = dict(
    config='System/Library/Watchdog/ThermalMonitor.bundle/N61AP.bundle/Info.plist',
    config_dest='System/Library/ThermalMonitor/N61AP-Info.plist',
    config_sha256='f739e04b9cd1c832fc3c4f6af5996e61abe96b700091241f82bebb7fe972dcc2',
    product=0x43a35, compare='a94687528900a0721f01096b', branch='b.ne',
    filter_words=2,
)
