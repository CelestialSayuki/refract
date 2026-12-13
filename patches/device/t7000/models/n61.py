"""iPhone 6（N61AP）的机型参数。数值来自本机 12.5.8（16H88）固件；标注"未核实"的来自 fork，没有 N61 的 IPSW 可对。"""
NAME = "N61"

WIFI_PREFIX = "tempranillo"
# TRX 与 N56 同值，clmb / txcb 各有自己的摘要
WIFI_15_SHA256 = ("3ba18c1fe074b77ed0d46b9cc43914633b9ca4fe90ae502c9e655d5c11a1c88a",
                  "6dbc2bd9fa70517ed3da80e04b590e326523546af28cf83b001e0fad3e19caa8",
                  "7a17d8fb97564207cf7abb416e0c2558ce477f46617e404d80cb90477a346bd8")
WIFI_15_LENGTHS = (513155, 5519, 310)

TOUCH_MERGE = "C1F59,1"
# 原生 DT 本来就是 multi-touch,n61，personality 匹配它；写死 n56/j96 会让触控驱动不启动
DT_TOUCH = ("multi-touch,n61", 16, "multi-touch,n61")

# 13 的 CommCenter：TelephonyRadiosGetProduct 对 N61AP 返回 0x1a，表按 product-0x11 索引；
# 把第 9 项（字节 18..20）从未知机型改成已有的 Mav10 分支，并更新该 4KiB 页的 SHA-256 槽（未核实）
COMMCENTER_13 = dict(table_slot=(18, "0102"),
                     page_hash="443d51841ba41a50ac16dfecd0c75ce9219ec32c9df87d3500a24d97e33fd3ff")
MOTION_SHIFT = 4          # 枚举相邻 +4（未核实；before 字节会在写入前核对）
TELEPHONY_16_READY = True   # A8 共用 Mav10 与整套 product 值；DIAG HSIC 位置沿用 N56（只影响 USB 诊断）
MOTION_16_READY = False   # 16 的 motion 值还没从 N61 固件取出

THERMAL = dict(
    config='System/Library/Watchdog/ThermalMonitor.bundle/N61AP.bundle/Info.plist',
    config_dest='System/Library/ThermalMonitor/N61AP-Info.plist',
    config_sha256='f739e04b9cd1c832fc3c4f6af5996e61abe96b700091241f82bebb7fe972dcc2',
    product=0x43a35, compare='a94687528900a0721f01096b', branch='b.ne',
    filter_words=2,
)

NATIVE_KERNEL_SHA256 = 'ce698b1ac67f62efdced35278eb0d6014e253dc2b6313885b6f96dec52ae35d1'   # 未核实
