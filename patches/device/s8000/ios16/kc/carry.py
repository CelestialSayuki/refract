"""N66 的 16：把原机 15.8.8 的驱动搬进 iPad 5（J71s，同为 A9）16.7.16 内核的移植配置（REFRACT_PORT）。"""
NAME = "n66-carry16"
SPLIT_OLD = True
K12_PATH = "n66-19H422/kernel.raw"
K13_PATH = "j71s-20H392/kernel.raw"
CTOR12 = (0xfffffff00769f468, 0xfffffff00769fb84)      # OSMetaClass(名, 父, 大小) 与带 zone 的重载
CTOR13 = (0xfffffff0076cfea0, 0xfffffff0076d0860)
IOSERVICE_N12 = 168
NATIVE = "d21-20H392/kernel.raw"         # 所装系统自己的内核
ORDER = [
    "com.apple.driver.AppleSN2400Charger",
    "com.apple.driver.AppleBasebandN71",
    "com.apple.driver.AppleCS35L19Amp",
    "com.apple.driver.AppleCS42L71Audio",
    "com.apple.driver.AppleBCMWLANFirmware.Hashstore",
    "com.apple.driver.AppleMultitouchSPIN66",                # 只有触摸的匹配配置，没有代码
]

# 自动匹配给出两个候选的：AppleEmbeddedAudio 里同形的小函数，前后邻居的间距和读的字段（基类小了 8 字节）只和这三个对得上；
# 最后一个是 AppleEmbeddedPCIE 里基带上电要用的接口，同版本的 D20、D101 基带驱动引用的也是它
MANUAL = {0xfffffff0060a8e1c: 0xfffffff005da7eb8, 0xfffffff0060a9370: 0xfffffff005da840c, 0xfffffff0060a93ac: 0xfffffff005da8448,
          0xfffffff005f7f0d0: 0xfffffff005ecd1f8}

# 音频编解码里接收者推不出的虚调用
_TYPES = {
    "AppleCS42L71MikeyBus": (0x6bd5c3c, 0x6bd5d88, 0x6be2888),              # [音频+0xc18]，0x6bd5bcc 按它的大小和元类分配；最后一处是它的虚槽 314、315 用 this 直接调的
    "AppleCS42L71Mikey": (0x6bd6fd0, 0x6bd99f4, 0x6bd9cc0, 0x6bdbbb8),      # [音频+0xc08]，0x6bd63a0 分配
    "AppleARMIISDevice": (0x6bd787c, 0x6bd7988, 0x6bdaba4, 0x6be54c4),      # 和 Air 2 的 CS42L81 同样几处
}
SITE_SEEDS = {0xfffffff000000000 | a: c for c, sites in _TYPES.items() for a in sites}

# 音频对象里从 0x570 起的 6 个、每个 0x108 字节的结构：循环按下标取，基类大了 8 字节，起点跟着挪
WORDS = {0xfffffff000000000 | a: (word, word + (8 // size << 10)) for a, word, size in (
    (0x6bd90dc, 0x9115e300, 1),
    (0x6bd90e4, 0x3915c71f, 1),
    (0x6bdb83c, 0x3955c109, 1),
    (0x6bdb844, 0xf942c508, 8),
    (0x6bdb850, 0xb9457778, 4),
    (0x6bdb854, 0xf9433b60, 8),
    (0x6bdb85c, 0xb9466b75, 4),
    (0x6bdb860, 0xf9433b60, 8),
)}
SETTLED = dict.fromkeys((0xfffffff006bd90b0, 0xfffffff006bdb834), "上面那个循环的下标，从 0 起，不是偏移")
