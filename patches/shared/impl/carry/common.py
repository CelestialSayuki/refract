"""J72 往 14～17 的内核搬驱动时，关于新内核的事实（地址、槽号、字段）。说明见 docs/j72/15-17.md。

旧侧的地址是 12.5.8 的，槽号和字段偏移写的是 13 的，由 native.py 换回 12 的再用。
"""
from pathlib import Path

from core import firmware

ROOT = Path(__file__).resolve().parents[4]
FB, LEGACY = "IOMobileFramebuffer", "IOMobileFramebufferLegacy"
ADBE = "com.apple.driver.AppleH6ADBE0"

NEW = {14: "j96-18H17", 15: "j96-19H422", 16: "j42d-20M73", 17: "j42d-21M80"}


def new(version):
    """目标内核。"""
    return firmware.get(f"{NEW[version]}/kernel.raw")


# IOSurface 从 14 起只剩 16 个虚函数。旧槽：16 减引用（现在就是 release，槽 5）、26 取内存描述、28 平面偏移、29 平面行字节、33/34 平面宽高、35 平面大小、78 准备（15 起多一个参数，这里是苹果留的同参数包装）、
# 81 取格式（17 里苹果的驱动改用带长度的版本，这里是不带长度的那个，写的结构相同）、87 按名字取属性（名字是 C 字符串；同名的另一个收 OSString，接错了一读就崩）、96 取内存描述。16、28、29、33、34、35、81 和 AppleH7ADBE0 同一处调用核对过，26 按函数内容
SURFACE = {
    14: {16: 0xfffffff00608213c, 26: 0xfffffff006083f88, 28: 0xfffffff006084090, 29: 0xfffffff0060841f0, 30: 0xfffffff00608422c, 33: 0xfffffff006084104, 34: 0xfffffff00608413c, 35: 0xfffffff0060840c8, 78: 0xfffffff006086400, 81: 0xfffffff006085ae0, 87: 0xfffffff006085578, 96: 0xfffffff006085dac},
    15: {16: 0xfffffff005ef6da8, 26: 0xfffffff005ef8dbc, 28: 0xfffffff005ef8ecc, 29: 0xfffffff005ef902c, 30: 0xfffffff005ef9068, 33: 0xfffffff005ef8f40, 34: 0xfffffff005ef8f78, 35: 0xfffffff005ef8f04, 78: 0xfffffff005efb398, 81: 0xfffffff005efaad0, 87: 0xfffffff005efa554, 96: 0xfffffff005efadcc},
    16: {16: 0xfffffff00670e2ec, 26: 0xfffffff00671071c, 28: 0xfffffff006710934, 29: 0xfffffff006710da8, 30: 0xfffffff006710e68, 33: 0xfffffff006710ab0, 34: 0xfffffff006710b68, 35: 0xfffffff0067109f0, 78: 0xfffffff006713a54, 81: 0xfffffff0067130d4, 87: 0xfffffff006712b54, 96: 0xfffffff00670f140},
    17: {16: 0xfffffff0066849b0, 26: 0xfffffff006686ac8, 28: 0xfffffff006686d10, 29: 0xfffffff0066871fc, 30: 0xfffffff0066872d0, 33: 0xfffffff006686eb8, 34: 0xfffffff006686f84, 35: 0xfffffff006686de4, 78: 0xfffffff00668a050, 81: 0xfffffff0066895f8, 87: 0xfffffff00668b028, 96: 0xfffffff0066852fc},
}
LOOKUP = {14: 0xfffffff00608b9dc, 15: 0xfffffff005f011a4, 16: 0xfffffff00671be04, 17: 0xfffffff00669272c}          # IOSurfaceRoot 槽 172：按编号取 IOSurface
# AppleD2089PMU 继承的四个方法：两种找法不一致，按所在类的先后次序和里面取的槽号核对过
MANUAL = {v: dict(zip((0xfffffff008684840, 0xfffffff0086848d8, 0xfffffff008684970, 0xfffffff008684d98), to)) for v, to in {
    14: (0xfffffff006d4f0d8, 0xfffffff006d4f164, 0xfffffff006d4f1f0, 0xfffffff006d4f680), 15: (0xfffffff006ce01b8, 0xfffffff006ce0244, 0xfffffff006ce02d0, 0xfffffff006ce0764),
    16: (0xfffffff005fa71c0, 0xfffffff005fa7248, 0xfffffff005fa72d0, 0xfffffff005fa7760),
    17: (0xfffffff005ec61b8, 0xfffffff005ec6240, 0xfffffff005ec62c8, 0xfffffff005ec6758)}.items()}
MANUAL[17][0xfffffff008100a80] = 0xfffffff0064bf180                # Libm 的 expf，17 重写过；按常数认的（1/ln2 → 128/ln2）
MANUAL[16][0xfffffff00813e140] = 0xfffffff0066d70b4                # DP 链路速率码 → 比特率（×270 MHz）：前后邻居都对得上，新版多认一个速率码
MANUAL[17][0xfffffff00813e140] = 0xfffffff00664e1ac
# IO80211 的三个小函数（14 的地址）：改信道标志并通知、改省电状态；取接口名字的那个内联了（this+0xd8 → +0xe0）
MANUAL[14] |= {0xfffffff007fbcff0: 0xfffffff006343378, 0xfffffff007fb328c: 0xfffffff006334f78}
# 引擎对不上的函数，都只在回调里用到：
#   IO80211 setChanNoiseFloor、setChanNoiseFloorLTE、setChanCCA、setLQM（新版带着名字；setLQM 有两份，驱动调的是 IO80211Interface 那份，命令门在 [this+0x290]）
MANUAL[14] |= {0xfffffff007fb4770: 0xfffffff0063375c4, 0xfffffff007fb4790: 0xfffffff006337630, 0xfffffff007fb4654: 0xfffffff0063372f8, 0xfffffff007fbb438: 0xfffffff00633e288}
#   15 还有取发送队列统计的 [this+0x148] 虚槽 54（15 里是 61），没有队列就清零 0x60 字节；前后邻居对得上
MANUAL[15] |= {0xfffffff007fb4770: 0xfffffff0061ea3b8, 0xfffffff007fb4790: 0xfffffff0061ea424, 0xfffffff007fbd028: 0xfffffff0061f69b4,
               0xfffffff007fb4654: 0xfffffff0061e9e24, 0xfffffff007fbb438: 0xfffffff0061f1794}
#   DP：按 [this+0x1b8] 建事件来源（前后邻居都对得上；新版不再带匹配属性）、按宽高算宽高比编号（15 起把查表那个函数内联了）
for v, t in {14: (0xfffffff0061c1f50,), 15: (0xfffffff0060474d4, 0xfffffff005fe94d8), 16: (0xfffffff0066fa6d8, 0xfffffff006589cb4), 17: (0xfffffff006672840, 0xfffffff0064f941c)}.items():
    MANUAL[v] |= dict(zip((0xfffffff0081493cc, 0xfffffff00811ce68), t))
# 15：两个基类的构造函数、改信道标志并通知（setInfraChannel，字符串对上）；发链路状态事件、关定时器、转给对端管理、转发报文四个，另一份匹配配到了不相干的函数，逐条看过
MANUAL[15] |= {0xfffffff007fb3264: 0xfffffff0061e5b30, 0xfffffff007fbf104: 0xfffffff0062019a8, 0xfffffff007fb328c: 0xfffffff0061e7938, 0xfffffff007d20cd4: 0xfffffff005b52018,
               0xfffffff007fc6f68: 0xfffffff00625a53c, 0xfffffff007fc69d0: 0xfffffff0062589e8, 0xfffffff007fc6884: 0xfffffff00625759c}
# 16、17（旧无线框架整个搬，用到的更多）：带长度的 kfree（和 IOMallocData 成对）、flushOutputQueue、发链路状态事件、按进程查布尔权限（新框架自己也用它）、
# IOSkywalkFamily 的报链路状态 / 取链路头偏移 / 服务类别 / 是否广播（按最终调的内核函数对的），17 还有两个：一个元类的构造函数、取首个缓冲的数据偏移
MANUAL[16] |= {0xfffffff0075fa100: 0xfffffff0076fe2ec, 0xfffffff007d20984: 0xfffffff005ed1f1c, 0xfffffff007d20cd4: 0xfffffff005ed2390, 0xfffffff007da9f44: 0xfffffff005e51a6c,
               0xfffffff007e2f5e8: 0xfffffff005ee5f7c, }
MANUAL[17] |= {0xfffffff0075fa100: 0xfffffff00773a030, 0xfffffff007d20984: 0xfffffff005dc637c, 0xfffffff007d20cd4: 0xfffffff005dc67f0, 0xfffffff007d12da4: 0xfffffff005db6038,
               0xfffffff007e2f5e8: 0xfffffff005ddb678, 0xfffffff007e2a0a8: 0xfffffff005dda4a8}
INLINE = {14: {0xfffffff007fc69c8: 0x91038000}}
# 15 里只剩内联的：改省电状态（0x2e0 和虚槽 0x580 都没变，照抄）；取接口名字（this+0xd8 → [0x88]+0x38）
WRITTEN = {15: {0xfffffff007fbcff0: 11, 0xfffffff007fc69c8: (0xf9404400, 0x9100e000, 0xd65f03c0)}}
CTOR13 = {14: (0xfffffff007636bb0, 0xfffffff0076373ec), 15: (0xfffffff007687bb8, 0xfffffff0076882d4), 16: (0xfffffff0076a2d88, 0xfffffff0076a3748), 17: (0xfffffff0076de040, 0xfffffff0076de9d4)}

# tvOS 内核里没有、J72 设备树用得上的（16、17）。前一组 A8X 的 15.8.8 里也有，用 sharedNN.py（J81 那份配置改清单）先搬进底座；
SHARED = [
    "com.apple.driver.AppleIPAppender",
    "com.apple.driver.usb.hsic.cellular",
    "com.apple.driver.AppleEmbeddedAudioLibs",
    "com.apple.iokit.AppleARMIISAudio",
    "com.apple.driver.AppleEmbeddedAudio",
    "com.apple.iokit.IOMikeyBusFamily",
    "com.apple.driver.AppleSPU",
    "com.apple.driver.AppleEmbeddedLightSensor",
    "com.apple.driver.AppleCSEmbeddedAudio",
    "com.apple.driver.AppleCS42L81Audio",
    "com.apple.driver.AppleEmbeddedMikeyBus",
    "com.apple.driver.AppleMikeyBusAudio",
    "com.apple.driver.AppleDPDisplay",
    "com.apple.driver.AppleH6CameraInterface",
    "com.apple.driver.AppleOscar",
    "com.apple.driver.AppleEmbeddedProx",
    "com.apple.driver.AppleHDQGasGaugeControl",
    "com.apple.driver.AppleSynopsysOTGDevice",
]
# 16 的用户态要这几个功能都登记了才让 USB 上总线（音频、网卡、IDAM）；tvOS 内核没有
USB_FUNCTIONS = ["com.apple.driver." + name for name in ("AppleUSBAudio", "AppleUSBDeviceAudioController", "AppleUSBMike", "AppleIDAMInterface", "AppleUSBEthernetDevice")]
# USB 设备端（连电脑）：tvOS 自带的只会描述符 DMA；15.8.8 的还带着 A7 用的那条（usb-device,s5l8900x，普通 DMA）。各版驱动都只按设备树名字选路、
# 不读硬件能力位，A7 的控制器支不支持描述符 DMA 查不到依据，所以整个换成 15.8.8 的
USB = "com.apple.driver.AppleSynopsysOTGDevice"

# 16、17 的无线框架是另一套：IO80211Interface 只剩空壳（17 删了）、IO80211P2PInterface 删了，控制器只认 Skywalk 网卡，旧驱动接不上。
# 所以连 12.5.8 的 IO80211Family 和 corecapture 一起搬，换掉新的（新的只有 A8 的 Wi-Fi 驱动在用）；用户态那边见 docs/j72/15-17.md
OLD_WIFI = ["com.apple.driver.corecapture", "com.apple.iokit.IO80211Family"]

SAME_AS = {                                                      # A8 的同族近亲
    "com.apple.driver.AppleH6ADBE0": "com.apple.driver.AppleH7ADBE0",
    "com.apple.driver.AppleBCMWLANCoreLegacy": "com.apple.driver.AppleBCMWLANCore",
    "com.apple.AGXG3": "com.apple.AGXG4P",
}

CALLBACKS = {
    **dict.fromkeys((0xfffffff00868d318, 0xfffffff00868d3d4, 0xfffffff00868d468, 0xfffffff00868d488), "sysctl_req 的 oldfunc / newfunc"),
    **dict.fromkeys((0xfffffff008049304, 0xfffffff0080ac3d0, 0xfffffff0080aed48, 0xfffffff0080b349c), "C 回调结构 {对象, …, 函数}，不是虚表"),
    0xfffffff007d56b58: "成员函数指针来自 __DATA 里的 {名字, 函数, 0} 表，都不是虚函数",
    **dict.fromkeys((0xfffffff0087118f0, 0xfffffff008711964, 0xfffffff008711a68, 0xfffffff008711a88, 0xfffffff00871215c, 0xfffffff0087150b0, 0xfffffff0087155f8, 0xfffffff008715670),
                    "一起搬的 GPU 加速器类（直接继承 IOService）自己的槽 188～194，新旧编号相同"),
    **dict.fromkeys((0xfffffff008752a28, 0xfffffff008752a5c, 0xfffffff00875359c, 0xfffffff0087535d0), "GPU 命令队列 +0xa18 内嵌的对象，虚表 0x79dc198 全是驱动自己的函数"),
}
# GPU 对象池的第一个字段指回加速器（0x8745f1c 写入），经它读 +0x378
LOADS = {0xfffffff00868c340: "AppleD2089PMU",                                             # ADC 的中断回调：[this+0x40]，前面 0x868c1d0 同一个字段
         **dict.fromkeys((0xfffffff008778594, 0xfffffff0087785f8), "AGXAccelerator"),
         **dict.fromkeys((0xfffffff00820c2bc, 0xfffffff00820e350, 0xfffffff0082146a8, 0xfffffff008215ee4), "IOSurface"),                                         # 从交换请求或当前帧取的图层
         **dict.fromkeys((0xfffffff00821b3f8, 0xfffffff00821b51c, 0xfffffff00821b540), "AppleCLCD")}      # FeatureSubtitle 的第一个字段指回显示驱动

# 换帧：交换请求和基类里的当前帧都改成紧凑排列，次序也变了。旧框架 0xfffffff0066861ec 把请求逐项拷进当前帧，新框架同一函数（-O0）逐句对应：
# 14 0xfffffff0069069f0、15 0xfffffff00683dc60、16 0xfffffff0069d4534、17 0xfffffff00696b224。步长都没变；15 起由 3 层变 4 层，前 3 层含义相同
# (请求旧偏移, 当前帧旧偏移, 宽度, 请求新偏移 14～17, 当前帧新偏移 14～17)
REQUEST = "IOMFBSwapIORequest"
LAYERS = [
    (0x20, 0x840, 24, (0x5d0, 0x680, 0x888, 0xa40), (0xa98, 0xd70, 0x1168, 0x1358)),        # IOSurface *[3]
    (0x38, 0x858, 48, (0x11, 0x11, 0x11, 0x11), (0x871, 0xac1, 0xe61, 0x1051)),             # 矩形
    (0x80, 0x9a0, 48, (0x41, 0x51, 0x51, 0x51), (0x8a1, 0xb01, 0xea1, 0x1091)),             # 矩形
    (0x68, 0x984, 12, (0x1a0, 0x214, 0x214, 0x214), (0xa00, 0xcc4, 0x1064, 0x1254)),
    (0x74, 0xc60, 12, (0x1b8, 0x230, 0x234, 0x234), (0xce0, 0x1078, 0x1510, 0x1770)),       # float
    (0xb0, 0x978, 12, (0x1c4, 0x240, 0x244, 0x244), (0x9f4, 0xcb4, 0x1054, 0x1244)),
    (0xc0, 0x9d0, 24, (0x5a0, 0x640, 0x7f8, 0x9b0), (0xab0, 0xd90, 0x11b8, 0x13a8)),
    (0xd8, 0x9e8, 4, (0x1d0, 0x250, 0x258, 0x258), (0xa80, 0xd48, 0x10f0, 0x12e0)),         # 15 起元素变成 8 字节，只登记第 0 个
    (0xe8, 0x9f8, 24, (0x5b8, 0x660, 0x868, 0xa20), (0xac8, 0xdb0, 0x1228, 0x1418)),
    (0x100, 0x990, 16, (0x151, 0x1b1, 0x1b1, 0x1b1), (0x9b1, 0xc61, 0x1001, 0x11f1)),
    (0x198, 0x888, 12, (0x164, 0x1c4, 0x1c4, 0x1c4), (0x9c4, 0xc74, 0x1014, 0x1204)),
    (0x1a4, 0x894, 192, (0x71, 0x91, 0x91, 0x91), (0x8d1, 0xb41, 0xee1, 0x10d1)),           # 每层 0x40
    (0x264, 0x964, 16, (0x141, 0x1a1, 0x1a1, 0x1a1), (0x9a1, 0xc51, 0xff1, 0x11e1)),
    (0x274, 0x954, 16, (0x131, 0x191, 0x191, 0x191), (0x991, 0xc41, 0xfe1, 0x11d1)),
    (0x3cc, 0x974, 1, (0x1af, 0x228, 0x228, 0x228), (0xa0f, 0xcd8, 0x1078, 0x1268)),
    (0x378, 0xa8c, 4, (0x33c, 0x3cc, 0x424, 0x424), (0xa8c, 0xd68, 0x1160, 0x1350)),
]
# 交换请求的链表（+0x10 next、+0x18 prev）：AppleH7ADBE0 摘链表同一段代码
LINK = (0x630, 0x728, 0x968, 0xb90)
# 开机画面的格式：旧 0xc30 {格式, 平面数, 每像素字节[2], 行字节[2], 平面偏移[2], 基址, …} 共 0x30 字节，新的 0x70 字节 {格式, 平面数, 每像素字节[3], 行字节[3], 平面偏移[3], +0x30 基址（8 字节）[3], …}
# AppleH7ADBE0 启动时往里填（14 0xfffffff006d10268、17 0xfffffff006a9b630）
SPLASH = (0xc70, 0x1008, 0x14a0, 0x1700)
# IOSurface 自己的字段，按取值函数一一对应：编号、宽、高、像素格式、平面数、颜色空间（0xb4）、是否压缩。17 的后两项和宽高连读在 display.py 里改
SURFACE_FIELDS = {v: [(0xc, 0xc, 4), (0x90, 0x90, 8), (0xa4, 0xa4, 4), (0xb0, 0xb0, 8), (0x1f8, 0x200 if v == 16 else 0x1f8, 1)] for v in (14, 15, 16)}
SURFACE_FIELDS[17] = [(0xc, 0x10, 4), (0x90, 0x58, 4), (0x94, 0x60, 4), (0xa4, 0x80, 4), (0xb0, 0x98, 4)]
MOVED_FIELDS = {v: {REQUEST: [(0x10, LINK[n], 8), (0x18, LINK[n] + 8, 8), (0x168, (0x230, 0x2c0, 0x318, 0x318)[n], 4), (0xe4, (0x1ac, 0x224, 0x224, 0x224)[n], 3), (0x190, (0x25c, 0x2ec, 0x344, 0x344)[n], 4),
                              (0x380, (0x5e8, 0x6a0, 0x8a8, 0xa60)[n], 24), *((a, x[n], w) for a, _, w, x, _ in LAYERS)],
                    "IOSurface": SURFACE_FIELDS[v], FB: [(0xc6f, 0x8c, 1), (0xa14, (0xa15, 0xcdd, 0x1081, 0x1271)[n], 0x78), *((0xc30 + a, SPLASH[n] + b, w) for a, b, w in ((0, 0, 4), (4, 4, 4), (8, 8, 8), (0x10, 0x14, 8), (0x20, 0x30, 4))), *((b, y[n], w) for _, b, w, _, y in LAYERS)]} for n, v in enumerate((14, 15, 16, 17))}
# 指针类型：正在处理的交换请求、排队的第一个请求；图层数组的每一项都是 IOSurface
SWAP = {**dict.fromkeys(((FB, 0xad0), (FB, 0xad8), (REQUEST, 0x10)), REQUEST),
        **dict.fromkeys(((FB, 0xbc0), *((FB, 0x840 + 8 * i) for i in range(3)), *((REQUEST, 0x20 + 8 * i) for i in range(3))), "IOSurface")}
# 参数 1 是交换请求的函数（函数名、调用方都核对过）
REQUEST_ARGS = (0xfffffff00820dc84, 0xfffffff00820dfd4, 0xfffffff00820e1d4, 0xfffffff00820e2f8, 0xfffffff00820f480, 0xfffffff0082139a4, 0xfffffff008215e08, 0xfffffff008215eac, 0xfffffff008215fdc,
                0xfffffff00821b3e4, 0xfffffff00821b498, 0xfffffff00821b504)

# 15 起无线和 CoreCapture 的类只留一个指针，字段都搬到它指着的内存里：{类: {旧偏移: (逐级取指针的偏移, …, 最后的偏移)}}
# CCLogStream 0x138 → 日志选项结构（自己的内存 0x90 → +0x58，结构本身没变，取值函数槽 174/180 对过）；虚拟网卡 0xe8 接口编号（取值函数 0xfffffff006259c1c）
INNER = {
    14: {},
    15: {"CCLogStream": {0x138: (0x90, 0x58)}, "IO80211VirtualInterface": {0xe8: (0x88, 0x48)}},
    16: {},
    17: {},
}

# CCLogStream 15 起少一个虚函数：旧槽 178（取控制台级别）成了普通函数。逐个对过函数内容（设的属性名都一样）
LOG_SLOTS = {15: ({**{i: i for i in range(168, 178)}, 179: 178, 180: 179, 181: 180, 182: 181}, 0xfffffff005a9daf0)}
_low = lambda *a: [0xfffffff000000000 + x for x in a]
WIFI = {                                                                          # Wi-Fi 驱动里推不出接收者的虚调用，按参数和前后代码定的
    **dict.fromkeys(_low(0x7ff3f98, 0x7ff447c, 0x800322c, 0x8051fd0, 0x80520d4, 0x8052214, 0x8052268, 0x8057118, 0x805712c, 0x8057140, 0x80642ac, 0x80642c0), "CCLogStream"),   # 主类 +0x1dd0、虚拟网卡 +0x248
    **dict.fromkeys(_low(0x7fe7a18, 0x7fe7c0c, 0x7fe7dd0, 0x7fe7eb0, 0x7fe7fac, 0x802d324, 0x8042c7c, 0x806c8bc), "AppleBCMWLANBusInterface"),
    **dict.fromkeys(_low(0x8071bf0, 0x8071c98, 0x8071d2c, 0x8071e34, 0x8071f20, 0x8072184, 0x8072a48), "IOSerialStreamSync"),                                    # AppleBCMWLANChipUART +0x10：串口日志线程
    **dict.fromkeys(_low(0x80b11b4, 0x80b4f98, 0x80bd254), "AppleBCMWLANCore"),                 # 总线 +0x98（registerDriver 存的控制器）：取命令门，再睡眠 / 唤醒
    0xfffffff00804f990: "AppleBCMWLANCore",                                         # 调试命令处理函数的第二个参数，同一个函数里交给主类的 0xe415f8；取命令门再等 +0x400 的事件
}

# 驱动和无线框架之间传的结构，新框架改过的（两边的取法都反汇编对过）
# - 14、15 的扫描请求在 0x648 之后多了 4 字节：要扫几个网络名 0x650 → 0x654，名字表跟着挪
# - 15 的扫描结果从 0x98 变成 0x48c 字节：信标内容原来是 +0x90 的指针，现在直接接在 +0x8c；框架照新长度从驱动给的指针里抄。交出去之前展开成新的
CORE = "com.apple.driver.AppleBCMWLANCoreLegacy"
SCAN_REQUEST = {CORE: {0xfffffff00802f698: (0xb94652a9, 0xb94656a9), 0xfffffff00802f8f0: (0xb94652a8, 0xb94656a8), 0xfffffff00802f934: (0xb94652a9, 0xb94656a9), 0xfffffff00802f970: (0xb946592a, 0xb9465d2a), 0xfffffff00802f998: (0x91197121, 0x91198121)}}
# 14 起 IOAccelNewResourceArgs 的公共部分在 +0x38 插了 8 字节（0x60 → 0x68），接在后面的厂商段跟着后移。同一函数的 AGXG4P 13 读 0x60/0x68，14～17 读 0x68/0x70
RESOURCE_ARGS = {"com.apple.AGXG3": {0xfffffff0087790e0: (0xf9403295, 0xf9403695), 0xfffffff0087790f8: (0xf9403295, 0xf9403695), 0xfffffff008779194: (0x39418288, 0x3941a288), 0xfffffff0087793c4: (0xf9403288, 0xf9403688), 0xfffffff0087798e8: (0xf9403688, 0xf9403a88)}}
# 收到的 action 帧、probe 应答交给 IO80211 之后，14 起由对方释放（苹果自己的驱动同一处也不再释放）；照旧再放一次，开 AirPlay / 隔空投送时
# 报 m_free: freeing an already freed mbuf。后面的 cbz x0 改成总是跳过释放
RECEIVED_FRAMES = {CORE: {0xfffffff0080661c4: (0xb4000040, 0x14000002), 0xfffffff00806634c: (0xb4000100, 0x14000008)}}
# 14 起发给系统的两个事件变长了，新加的在尾部，补零到新长度：
# - 9 关联完成 0x10 → 0x98：框架见长度不对就不声不响地丢掉，wifid 等不到结果，加入 30 秒后算超时，网络也不记进已知列表（重启后不自动连）
# - 0x27 信号质量 0xa0 → 0xb4：wifid 见短了就丢，信号强度不更新。QBSS 段的有效标志从 +0x4c 挪到 +0x50（旧的终端数），内部也变了，不给
EVENTS = {CORE: {0xfffffff00803a3e8: (0x321d07e8, 0x52801408), 0xfffffff00803a3ec: (0x52801709, 0x52802809), 0xfffffff00803cdd0: (0x52801403, 0x52801683)}}     # 两种申请长度；发送长度
EVENT_HOOKS = {0xfffffff00803a4ac: ((0x52800129, 0x5280130a, 0x29002909), 0),                     # str d0, [x8]：这一段的头改成 {9, 0x98}
               0xfffffff00803cdd4: ((("data", 2), 0xd2800009, 0xf8696a6a, 0xf829684a, 0x91002129, 0xf102813f, 0x54ffff81,       # mov x2, x19：换成抄好的一份
                                     0xa90a7c5f, 0xb900b05f, 0x3901405f), 0xb8)}
# wifid 设属性（路由器地址、IP 地址、漫游参数、睡眠唤醒等）以前直接设到服务上，现在走编号 0x17f 的请求；旧驱动不认识这个编号，全部报 102。
# 照 15 自己的驱动转过去：请求 +8 是解好包的对象，交给原有的 setProperties（槽 0x160）
SET_PROPERTY = {0xfffffff007ff49a8: ((0x7105feff, 0x540000e1, 0xf9400661, 0xaa1403e0, 0xf9400288, 0xf940b108, 0xd63f0100, 0x2a0003f6, 0x71039aff), 0)}
CODE_EDITS = {14: {**SCAN_REQUEST | RESOURCE_ARGS, CORE: {**SCAN_REQUEST[CORE], **RECEIVED_FRAMES[CORE], **EVENTS[CORE]}}, 16: RESOURCE_ARGS, 17: RESOURCE_ARGS}
CODE_EDITS[15] = {**SCAN_REQUEST | RESOURCE_ARGS, CORE: {**SCAN_REQUEST[CORE], **EVENTS[CORE]}}                        # 15 收 mbuf 的那个入口（MANUAL 里的 0x7fc6884）复制一份，原来的还是驱动自己放
HOOKS = {14: {CORE: EVENT_HOOKS}, 15: {CORE: {**EVENT_HOOKS, **SET_PROPERTY, 0xfffffff007ff7f78: ((                                                # str x22, [x19]：x22 旧结果，x19 放指针的地方，后面直接返回
    ("data", 9), 0xd2800008, 0xb8686acb, 0xb828692b, 0x91001108, 0xf102311f, 0x54ffff83,       # 抄前 0x8c 字节
    0x794116ca, 0xf9404acc, 0x5280800b, 0x6b0b015f, 0x1a8b914a, 0xf100019f, 0x1a8a03ea, 0x7901152a,      # 长度最多 0x400，没有内容就记 0
    0x9102312d, 0x340000aa, 0x3840158b, 0x380015ab, 0x5100054a, 0x17fffffc, 0xf9000269), 0x48c),      # 抄内容；str x9, [x19]
    # 当前网络（编号 103）是同一个结构，驱动直接填进框架给的缓冲区（15 是 0x48c 字节）：填完就地展开。不展开的话系统看不到加密方式，当成 WEP，加入网络一直等到超时
    0xfffffff007ff86ec: ((0xf81f0fe1, 0xd63f0100, 0xf84107e1, 0x7941142a, 0xf940482c,           # 记下缓冲区；blr x8；取长度、内容指针
    0x5280800b, 0x6b0b015f, 0x1a8b914a, 0xf100019f, 0x1a8a03ea, 0x7901142a, 0xf900483f,         # 长度最多 0x400，没有内容就记 0；清掉指针
    0x9102302d, 0x340000aa, 0x3840158b, 0x380015ab, 0x5100054a, 0x17fffffc), 0)}}}

# 显示驱动：this+0xb70 是 IOSurfaceRoot，从它取出 IOSurface 再用
SITES = {0xfffffff008217a18: "IOSurfaceRoot", **dict.fromkeys((0xfffffff008217a34, 0xfffffff008217a48, 0xfffffff008217ac8), "IOSurface")}

# 显示接口控制器（内屏 eDP），和同基类的 AppleANXDPTXController 新旧两份并排核对。14 起：
# - 181～187、234～236 音频命令队列挪出控制器（内屏没有音频；问命令数的地方只打日志，完成命令要先有命令才会走到）
# - 219、274、275 链路保护类型和展频频率的存取，删了；193→191 链路保护上限变成纯虚，A7 的控制器从来返回 0
# - 220 和 221 合成 218
# - 设电源 198、链路速率 283、通道数 285 挪到基类内嵌的两个接口对象上，框架写完面板的 DPCD 0x100/0x101 从那里回调
DP = "IODPController"
DPTX = "AppleSamsungDPTXController"
DP_GONE = {184, 187, 198, 219, 235, 236, 274, 275, 283, 285}
FB_GONE = {14: (280,), **dict.fromkeys((15, 16, 17), (*range(218, 226), 280))}      # 显示基类删掉的虚函数（13 的槽号）
DP_ZERO = {14: 0xfffffff0061979ac, 15: 0xfffffff006018a10, 16: 0xfffffff0066c8a10, 17: 0xfffffff00663da88}      # mov w0, #0; ret（槽 194 的默认实现）
DP_LANES = ("own", 0xfffffff008159a18)
DP_FIELDS = [(0xf0, 0x100, 8), (0x140, 0xb8, 4)]                                   # 事件日志；调试开关
DP_SITES = {0xfffffff008155368: DPTX, **dict.fromkeys((0xfffffff00815a1f8, 0xfffffff00815b4e4, 0xfffffff00815b6ec, 0xfffffff00815eb04, 0xfffffff00815f484, 0xfffffff008160f30), "IODPDevice")}
