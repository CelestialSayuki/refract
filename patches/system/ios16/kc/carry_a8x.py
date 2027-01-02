"""J81（iPad Air 2，A8X）驱动搬进 tvOS 16.6 内核的移植配置：旧 = J81 自己的 iPadOS 15.8.8 内核，新 = Apple TV HD（J42d）的 tvOS 16.6 内核。

15→16 的 OSObject / IOService 虚表没有插槽，差别只在个别家族（ApplePMGR 多了 17 个虚函数、大 0x1ad0）。
"""

from patches.shared.kc.carry.kernels import between as _between

NAME = "j81-tvos16"
MOVED_FIELDS = _between(15, 16)

# 驱动自己在栈上拼的交换参数变大了；只有最后一个字节跟着挪到末尾
GROWN_STACK = {"com.apple.driver.AppleH7GADBE0": {(0x318, 0x46c): {0x317: 0x46b}}}

# 交换请求的指针从哪来：下面这些函数的参数（下标），和显示基类里“正在处理的请求”。之后的传播、改写、认不出就报错都由引擎做
_REQUEST = "IOMFBSwapIORequest"
STRUCT_TYPES = (_REQUEST,)
RECEIVER_SEEDS = {"com.apple.driver.AppleH7GADBE0": {0xfffffff000000000 | f: {r: _REQUEST} for r, functions in {
    1: (0x6c9f918, 0x6ca5f9c, 0x6ca7a04, 0x6ca7eb0, 0x6ca81d4, 0x6ca851c, 0x6ca85bc, 0x6cb9714, 0x6cbbe24, 0x6cbbec0, 0x6ca803c, 0x6caae68),
    2: (0x6ca4408,)}.items() for f in functions}}
SPLIT_OLD = True
KALLOC_FLAGS = 0x60      # xnu 8792 起 kalloc_type_view_parse 要求；J81 15.8.8 的 ProvInfoIOKit 没带
K12_PATH = "j81-19H422/kernel.raw"
K13_PATH = "j42d-20M73/kernel.raw"
CTOR12 = (0xfffffff007687bb8, 0xfffffff0076882d4)      # OSMetaClass(名, 父, 大小) 与带 zone 的重载
CTOR13 = (0xfffffff0076a2d88, 0xfffffff0076a3748)
IOSERVICE_N12 = 168
NATIVE = "j71s-20H392/kernel.raw"     # 所装系统（iPad 5 的 16.7.16）自己的内核，里面有同版本的原生音频、传感器等驱动

# 没列的：ASIOKit 的代码区里混着数据；基带那三个 J81 用不到。原因见 docs/j81/16.md
ORDER = [
    "com.apple.driver.AppleT7001",
    "com.apple.driver.AppleT7001PMGR",
    "com.apple.driver.AppleD2207PMU",
    "com.apple.AGXFirmwareKextG4G",
    "com.apple.AGXG4G",
    "com.apple.driver.AppleC26Charger",
    "com.apple.driver.AppleTemperatureSensor",
    "com.apple.driver.AppleEmbeddedAudioLibs",
    "com.apple.iokit.AppleARMIISAudio",
    "com.apple.driver.AppleEmbeddedAudio",
    "com.apple.iokit.IOMikeyBusFamily",
    "com.apple.iokit.AppleSEPGenericTransfer",
    "com.apple.driver.AppleBiometricSensor",
    "com.apple.iokit.IOBiometricFamily",
    "com.apple.driver.AppleMesaSEPDriver",
    "com.apple.driver.usb.serial",
    "com.apple.driver.AppleSPU",
    "com.apple.driver.usb.cdc",
    "com.apple.iokit.IOSCSIArchitectureModelFamily",
    "com.apple.iokit.IOSCSIBlockCommandsDevice",
    "com.apple.iokit.IOUSBMassStorageDriver",
    "com.apple.driver.AppleEmbeddedLightSensor",
    "com.apple.driver.AppleCSEmbeddedAudio",
    "com.apple.driver.AppleCS42L81Audio",
    "com.apple.filesystems.lifs",
    "com.apple.driver.ProvInfoIOKit",
    "com.apple.driver.AppleEmbeddedMikeyBus",
    "com.apple.driver.AppleMikeyBusAudio",
    "com.apple.driver.AppleDPDisplay",
    "com.apple.driver.usb.cdc.ncm",
    "com.apple.driver.AppleUSBEthernetDevice",
    "com.apple.driver.AppleSSE",
    "com.apple.iokit.IOUserEthernet",
    "com.apple.driver.AppleUSBAudio",
    "com.apple.driver.AppleUSBCardReader",
    "com.apple.driver.AppleUSBTopCaseDriver",
    "com.apple.driver.LSKDIOKit",
    "com.apple.driver.AppleH6CameraInterface",
    "com.apple.driver.AppleUSBMike",
    "com.apple.driver.AppleOscar",
    "com.apple.driver.AppleEmbeddedProx",
    "com.apple.driver.driverkit.serial",
    "com.apple.driver.AppleStockholmControl",
    "com.apple.driver.usb.cdc.ecm",
    "com.apple.driver.AppleUSBDeviceAudioController",
    "com.apple.driver.usb.ethernet.asix",
    "com.apple.driver.AppleHDQGasGaugeControl",
    "com.apple.driver.usb.cdc.acm",
    "com.apple.driver.AppleActuatorDriver",
    "com.apple.driver.AppleMAX98721Amp",
    "com.apple.driver.AppleUSBEthernetHost",
    "com.apple.driver.AppleIDAMInterface",
    "com.apple.driver.AppleBiometricServices",
    "com.apple.driver.AppleH7GADBE0",
    "com.apple.driver.AppleMultitouchSPIJ82",                # 只有触摸的匹配配置，没有代码
]

SAME_AS = {
    "com.apple.driver.AppleT7001PMGR": "com.apple.driver.AppleT7000PMGR",
    "com.apple.AGXG4G": "com.apple.AGXG4P",
    "com.apple.driver.AppleH7GADBE0": "com.apple.driver.AppleH7ADBE0",
    "com.apple.driver.AppleD2207PMU": "com.apple.driver.AppleD2186PMU",
}

# J81 的 PMGR kext 里自带一份 A8 的类；tvOS 内核里有它们的 16 版，直接用那份，子类接在后面
KEPT_IN = {"AppleT7000PMGR": "com.apple.driver.AppleT7000PMGR",
           "AppleT7000PMGRFunctionClearSOCHOT0Dithering": "com.apple.driver.AppleT7000PMGR"}

# 两条自动匹配给出不同结果、或都没有结果的，逐个比过代码
MANUAL = {
    0xfffffff006324cc4: 0xfffffff00664fde8,                        # AppleSEPManager：转发给“端点在不在”，前后邻居和转发目标都对得上
    0xfffffff00665794c: 0xfffffff006a4a7b0,
    0xfffffff006324ccc: 0xfffffff00664fdf0,
    0xfffffff006324cd4: 0xfffffff00664fdf8,
    0xfffffff005bbc3a8: 0xfffffff005e73b9c,
    0xfffffff005f34038: 0xfffffff006a1a038,
    0xfffffff005b27d0c: 0xfffffff005d73958,
    0xfffffff00612c47c: 0xfffffff006d595c0,
    0xfffffff005ba5fdc: 0xfffffff005e51b14,
    0xfffffff00614476c: 0xfffffff005fe067c,
    0xfffffff005c41ec4: 0xfffffff0068b5c50,
    0xfffffff005f0cde0: 0xfffffff0067107c4,
    0xfffffff005bf2108: 0xfffffff006519108,
}

_TYPES = {
    "AppleCSCodecMikey": (0xfffffff005ce40f4, 0xfffffff005ce4110, 0xfffffff005ce415c, 0xfffffff005ce416c, 0xfffffff005ce41ac,),      # 自己的虚槽 239
    "AppleCS42L81Audio": (0xfffffff005dc2604, 0xfffffff005dc2830, 0xfffffff005dc2868,),      # 0x5dc1dac 的 this
    "AppleCS42L81Mikey": (0xfffffff005dc3380, 0xfffffff005dc35d8,),      # [音频+0x250]，同时交给 AppleCSCodecMikey 的方法
    "AppleARMSPIDevice": (0xfffffff005dc59a8, 0xfffffff005dc6580, 0xfffffff005dc68ec,),      # [音频+0x1b8]，AppleCSSPIAudio 里转换过
    "IOMikeyBusDockPort": (0xfffffff005dc7a14, 0xfffffff005dc8800,),      # 刚用它的元类分配出来
    "AppleEmbeddedAudio": (0xfffffff005cdc488, 0xfffffff005cdc4c0,),      # 0x5cdb7e0 转换过再返回
    "IOAudio2Device": (0xfffffff005f67850,),      # 接着交给 IOAudio2Family 的 0x5ca79a0；17.7 原生的取 186
    "AppleARMIISDevice": (0xfffffff005dc1fd4, 0xfffffff005dc20f0, 0xfffffff005dc9d24, 0xfffffff005caba90, 0xfffffff005cabab0,),      # 0x5cdb504 取 [AppleSecondaryAudio+0x238]；[音频设备+0x1b8] 和存进去的参数
    "AppleEmbeddedAudioDevice": (0xfffffff005cc17e0,),      # 刚用它的元类分配出来
    "IOSkywalkNetworkInterface": (0xfffffff005ddd848, 0xfffffff005dddb9c, 0xfffffff005dde084, 0xfffffff005dde2d8, 0xfffffff005dde38c, 0xfffffff005dde3c8, 0xfffffff005dde4ec,
                                  0xfffffff005dde574, 0xfffffff005dde77c,),      # AppleIPAppender 的 Skywalk 接口；16.7、17.7 原生的都取 176
    "AppleCS42L81MikeyBus": (0xfffffff005dc70e8, 0xfffffff005dc2d4c, 0xfffffff005dc2e48, 0xfffffff005dc2f0c,),      # 虚槽 313～315 直接调用；[音频+0x228]，0x5dc15b4 分配
    "IOUSBMassStorageDriver": (0xfffffff0064349b4,),      # 0x6434334 的 this；这个驱动里只有它有 202 槽
    "AppleUSBAudioStream": (0xfffffff0063d8ad8, 0xfffffff0063df1d4,),      # 0x63d8148 由引擎和流调用，字段对得上流；0x63df100 是流登记的回调
    "AppleUSBAudioDevice": (0xfffffff00638d788, 0xfffffff00638ddf4,      # 0x638d040 用 this 登记的回调
                            0xfffffff0063d8ac0, 0xfffffff0063d8b94, 0xfffffff0063d8e3c,),      # [流+0x2f0]
    "AppleSPUHIDDevice": (0xfffffff005c7f928,),      # 用户客户端 start 里转换过的 provider
    "AppleUSBHostPort": (0xfffffff0064300e0,),      # 0x6430070 转换过
    "com_apple_driver_AppleUSBCardReaderSBC": (0xfffffff006439b40,),      # 自己的虚槽
    "IOUSBHostDevice": (0xfffffff0069429a8,),      # IOUSBHostInterface 槽 192 getDevice
    "AppleMesaSEPDriverInterface": (0xfffffff0066d4530,),      # 0x66d196c 按类名转换
    "AppleOscarHIDEventService": (0xfffffff006624cd4,),      # 0x6624a84 登记的回调
    "AppleOscarProcessor": (0xfffffff00662a3c4, 0xfffffff00662a468, 0xfffffff00662a4b4, 0xfffffff00662a4f8,),      # 用户客户端 start 里转换过的 provider
    "AppleOscarCMA": (0xfffffff00662e100,),      # 自己的虚槽 168 登记的回调
    "AppleARMIICDevice": (0xfffffff0060651a0, 0xfffffff0060665a0, 0xfffffff00607169c, 0xfffffff0060716d8, 0xfffffff006071708, 0xfffffff006071740, 0xfffffff006071774, 0xfffffff0060717ac,),      # 0x60631d0 转换过；其余参数同是 (子地址, 写, 长, 读, 长)
    "AppleDPDisplayComponent": (0xfffffff006066988,),      # 按 x8 返回 0x34 字节结构
    "IODPController": (0xfffffff006cafde4, 0xfffffff006cafe10, 0xfffffff006cafe48, 0xfffffff006cb4b94, 0xfffffff006cb4bd4, 0xfffffff006cb4c28,),      # 16.6 的 AppleH7ADBE0 同一段代码槽号相同
}
SITE_SEEDS = {a: c for c, sites in _TYPES.items() for a in sites}

CALL_SEEDS = dict.fromkeys((0xfffffff006ca8c14, 0xfffffff006ca8ccc), "IOMFBSwapIORequest")     # 现取一个请求
LOAD_SEEDS = dict.fromkeys((0xfffffff006caae40, 0xfffffff006caaea4), "AppleCLCD")     # FeatureSubtitle 的第一个字段指回显示驱动（A7 同样登记）
FIELD_SEEDS = {
    ("IOMFBSwapIORequest", 0x728): "IOMFBSwapIORequest",     # 链表的 next、prev
    ("IOMFBSwapIORequest", 0x730): "IOMFBSwapIORequest",
    ("IOMobileFramebufferLegacy", 0xe88): "IOMFBSwapIORequest",
    ("IOMobileFramebufferLegacy", 0xe80): "IOMFBSwapIORequest",
    ("AppleEmbeddedAudio", 0x138): "AppleEmbeddedAudioButtons",
    ("AppleSecondaryAudioFunction", 0x38): "AppleEmbeddedAudio",          # 0x5cc6254 建的时候传的 this
    ("AppleSecondaryAudio", 0x238): "AppleARMIISDevice",                  # 0x5cd536c 转换过
    ("AppleARMIISAudioDevice", 0x1b8): "AppleARMIISDevice",
    ("AppleUSBAudioStream", 0x2f0): "AppleUSBAudioDevice",                # 0x63d62e8（槽 196）存进去的前两个参数
    ("AppleUSBAudioStream", 0x2f8): "AppleUSBAudioEngine",
}

SETTLED = {
    0xfffffff006cf0fe0: "sysctl_req 的 oldfunc（+0x28）/ newfunc（+0x48），C 结构里的函数指针；16.6 的 AppleD2186PMU 用同样的偏移",
    0xfffffff006cf10a8: "sysctl_req 的 oldfunc（+0x28）/ newfunc（+0x48），C 结构里的函数指针；16.6 的 AppleD2186PMU 用同样的偏移",
    0xfffffff006cf113c: "sysctl_req 的 oldfunc（+0x28）/ newfunc（+0x48），C 结构里的函数指针；16.6 的 AppleD2186PMU 用同样的偏移",
    0xfffffff006cf1160: "sysctl_req 的 oldfunc（+0x28）/ newfunc（+0x48），C 结构里的函数指针；16.6 的 AppleD2186PMU 用同样的偏移",
    0xfffffff0065cb838: "C 回调表",
    0xfffffff006351960: "OSData 槽 27 getBytesNoCopy，15、16、17 相同。对象由 0x6351890 / 0x63518fc 经指针参数交回来，接着按 {长度, 内容} 写进回复；16.7、17.7 原生的 0x5efcc0c、0x647bdec 取同一个槽",
    0xfffffff0063525ec: "内存描述符槽 35，15、16 相同",
    0xfffffff00684f9ec: "内存描述符槽 43 appendBytes，15、16 相同",
    0xfffffff00684fa68: "同上",
    0xfffffff0063cbc70: "直接取 AppleUSBAudioDevice 自己的虚表槽 134，在 IOService 范围内，没有位移",
    0xfffffff005e0ed4c: "等 AppleSTDP2700 出现才往下走，J81 没有这个硬件",
}

# 171～173 只转发给成员对象的 36/37/39 槽，成员在 16 里整体 +1，三个的次序没变
KEPT_VSLOTS = dict.fromkeys(("IODPDevice", "IOAVController", "IODPController", "IODPEmbeddedDevice", "IODPVirtualDevice"), {171: 171, 172: 172, 173: 173})
