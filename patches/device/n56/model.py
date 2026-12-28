"""iPhone 6 Plus（N56AP）的机型参数。数值来自本机 12.5.8（16H88）固件，注释写了各自的消费者。"""
NAME = "N56"

# Wi-Fi B1 固件文件名前缀
WIFI_PREFIX = "barbera"

# 13 的触摸 personality：mt-merge-personality
TOUCH_MERGE = "C1F5A,1"
# DT 触摸节点 compatible（字符串, 长度, 日志标签）；N56 保留 j96 作 fallback
DT_TOUCH = ("multi-touch,n56\x00multi-touch,j96\x00", 32, "multi-touch,j96 alias")

# 13 的 CommCenter 产品表：None = 沿用 N56 的原表
COMMCENTER_13 = None
# 15 的 motion 分派表：N61 的项紧跟 N56 之后，locationd 表前 2 项、cache 表第 0/1/4/5 项各偏移 SHIFT
MOTION_SHIFT = 0
# 16 的 telephony 补丁已有该机型的值（A8 共用 Mav10 与整套 product 值）
TELEPHONY_16_READY = True
# 16 的 motion 补丁是否已有该机型的值
MOTION_16_READY = True

# 法规图：型号对应的那张（A/B）、文件名后缀
REGULATORY = dict(variants={"A1522": "A", "A1524": "B"}, suffix="_3only_@3x~iphone.png")

# 热管理（12.5.8 原生 ThermalMonitor 里该机型类）
THERMAL = dict(
    config='System/Library/Watchdog/ThermalMonitor.bundle/N56AP.bundle/Info.plist',
    config_dest='System/Library/ThermalMonitor/N56AP-Info.plist',
    config_sha256='4d2bcb80cce8af4819f02656b766896aade37151d88b346c3d11df6fc0501817',
    product=0x427ac, compare='89f584528900a0721f01096b', branch='b.eq',
    filter_words=3,
)
