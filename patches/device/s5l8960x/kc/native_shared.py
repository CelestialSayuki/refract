"""16、17 的内核里没有、A8X 上也有的那些驱动（音频、传感器、相机、USB 功能等）：从 12.5.8 直接搬时要人工认的对象类型。"""
from patches.device.s5l8960x.kc import common as C
from patches.device.s5l8960x.kc.display import load
from patches.device.s5l8960x.kc.native_calls import WORK_LOOP

NATIVE = {16: "j71s-20H392/kernel.raw", 17: "j71b-21H472/kernel.raw"}                           # 所装系统（iPad 5 的 16.7.16）自己的内核，里面有同版本的原生音频、传感器等驱动
ORDER = [b for b in C.SHARED if not b.endswith(("AudioLibs", "AppleSPU"))]                   # 这两个 12 没有，A7 用不上
_ = "com.apple.driver."
OSCAR = _ + "AppleOscar"
USB_AUDIO, USB_ETHERNET = _ + "AppleUSBAudio", _ + "AppleUSBEthernetDevice"
MIKEY, DISPLAY, CODEC, CELLULAR, PROX = "com.apple.iokit.IOMikeyBusFamily", _ + "AppleDPDisplay", _ + "AppleCSEmbeddedAudio", _ + "usb.cellular", _ + "AppleEmbeddedProx"
PROCESSOR = "AppleOscarProcessor"


def _of(cls, *functions, arg=0):
    return {0xfffffff000000000 | f: {arg: cls} for f in functions}


def _at(cls, *sites):
    return {0xfffffff000000000 | a: cls for a in sites}


# 回调和用户客户端方法的参数：在哪个类的方法里登记的，第 0 个就是哪个类
RECEIVERS = {
    OSCAR: {
        **_of(PROCESSOR, 0x83f0fe4, 0x83f1090, 0x83f20c4, 0x83fca14, 0x83fca24, 0x83fcc38, 0x83fcc68, 0x83fccb4, 0x83fccf4, 0x83fcd28, 0x83fcd34,
              0x83fcb08, 0x83fcb4c, 0x83fcb98, 0x83fcfb0, 0x83fd0c8, 0x83fd1b4),
        **_of("AppleOscarHIDEventService", 0x83f92b0, 0x83f96a0),
        **_of("AppleOscarAccelerometer", 0x83fa410), **_of("AppleOscarGyro", 0x83faf90), **_of("AppleOscarCompass", 0x83fb89c),
        **_of("AppleOscarCMA", 0x83ff908, 0x83ffc54, 0x83ffa5c),
        **_of("com_apple_oscar_firmware_userclient", 0x83f05d4),
        0xfffffff0083f1e00: {1: "IOTimerEventSource"},
        0xfffffff0083f20c4: {0: PROCESSOR, 1: "IOTimerEventSource"},
        0xfffffff0083fdc14: {1: "IOSlaveFirmware"},
        **{0xfffffff000000000 | f: {1: "OSDictionary"} for f in (0x83fb478, 0x83fa8fc, 0x83fc634, 0x83fbdd8, 0x83f9c84)},      # 按字符串键取值
    },
    USB_AUDIO: {
        **_of("Audio2Control", 0x824a5b8, 0x824a620, 0x824aae4, 0x824b34c, 0x824a2e4, 0x827184c, arg=1),
        **_of("AppleUSBAudioEngine", 0x8246dec, 0x8248ad0, 0x824915c, arg=1), **_of("Audio2SelectorControl", 0x82476e0, arg=1),
        **_of("Audio2Stream", 0x8279b40, arg=1), **_of("AppleUSBAudioDevice", 0x82426a0),
        **_of("OSArray", 0x8254fd4, 0x82486f8, 0x8255a98, arg=1), **_of("OSArray", 0x824d510, 0x824fe78, arg=3),
        **{0xfffffff000000000 | f: {0: "OSDictionary", 1: "OSArray"} for f in (0x8262090, 0x82646ec, 0x8260578, 0x8266a30, 0x8266070)},
        0xfffffff00827729c: {0: "AppleUSBAudioControlInterface", 1: "OSArray"},
        0xfffffff00827f088: {1: "AppleUSBAudioDevice", 2: "AppleUSBAudioEngine"},
    },
    DISPLAY: {
        0xfffffff00814dd0c: {0: "AppleDPDisplayPowerController", 1: "IODPDevice"},
        **_of("AppleDPDisplayPowerController", 0x814dc2c, 0x814e208, 0x814e814, 0x814e4ec),
        **_of("AppleAgileDPDisplaySACController", 0x81535e0, 0x815367c, 0x8153b60, 0x8153bf8, 0x8153c90, 0x8153d4c),
        **_of("AppleAgileDPDisplay", 0x81537c0, arg=1), **_of("AppleDPDisplayComponent", 0x814f60c, arg=1),
        **_of("AppleARMIICDevice", 0x8150b68, 0x8150ba8, arg=1), **_of("OSDictionary", 0x814ecf0, arg=1), **_of("IOService", 0x8151080, 0x81516d4, arg=1),
    },
    MIKEY: {**_of("IOMikeyBusBulkPipe", 0x7e7d244), **_of("IOMikeyBusDevice", 0x7e7a384), **_of("IOMikeyBusBulkPipeUserClient", 0x7e7f1ac)},
    CODEC: {
        **_of("AppleCSHTDCodecMikey", 0x7e07700, 0x7e06d5c), **_of("AppleEmbeddedButtonController", 0x7e03508, 0x7e03514),
        **_of("AppleMikeyReceiver", 0x7e046e0), **_of("OSDictionary", 0x7e03ac0, arg=2),
    },
    _ + "AppleCS42L81Audio": _of("AppleCS42L81Audio", 0x7e832c8),
    _ + "AppleEmbeddedMikeyBus": _of("AppleCS46L21Device", 0x7f3dfa0),
    PROX: {**_of("AppleEmbeddedI2CProx", 0x84628c0), **_of("AppleAD7147A", 0x8463350)},
    "com.apple.iokit.AppleARMIISAudio": {
        **_of("AppleARMIISAudioDevice", 0x7de4e58, 0x7de4e94), 0xfffffff007de60a4: {0: "AppleARMIISAudioDevice", 1: "AppleARMIISAudioDevice"},
        **_of("AppleARMDMAAudioDevice", 0x7de7e34),
    },
    _ + "AppleUSBMike": _of("AppleUSBMike", 0x83e23e4),
    USB_ETHERNET: _of("IOEthernetInterface", 0x81b9cec, arg=1),
}
CAMERA = _ + "AppleH6CameraInterface"
RECEIVERS[CAMERA] = _of("AppleH6CamIn", 0x83d67ec, 0x83d9704) | _of("AppleH6CamInUserClient", 0x83dd830, 0x83dd87c, 0x83dd89c, 0x83dd8bc, 0x83dd8c4, 0x83dd900, 0x83dd920, 0x83dd92c, 0x83dd93c, 0x83dd944, 0x83dd950, 0x83dd960,
                        0x83dd974, 0x83dd994, 0x83dd9b4, 0x83dd9d8, 0x83dd9e8, 0x83dda00, 0x83dda14, 0x83dda34, 0x83dda48, 0x83dda58, 0x83dda70, 0x83dda84,
                        0x83ddaa0, 0x83ddab4, 0x83ddacc, 0x83ddae4, 0x83ddafc, 0x83ddb08, 0x83ddb10, 0x83ddb1c, 0x83ddb28, 0x83ddb4c, 0x83ddb64, 0x83ddb7c)
FIELDS = {
    ("IOSlaveProcessor", 0x88): "IOSlaveCPU",                 # 在它上面登记中断：槽 170，15.8.8 同一处是 172
    ("IOEventSource", 0x30): "IOWorkLoop",
    ("com_apple_oscar_firmware_userclient", 0xd8): "AppleOscarFirmware",
    ("AppleUSBAudioDevice", 0x188): "IOUSBHostPipe",          # copyPipe 的返回值：槽 30、37、39 不是都 +1
    ("AppleUSBAudioControlInterface", 0x18): "IOUSBHostInterface",
    ("AppleUSBAudioStream", 0x2b0): "IOService", ("AppleUSBAudioStream", 0x2c8): "AppleUSBAudioDevice", ("AppleUSBAudioStream", 0x2d0): "AppleUSBAudioEngine",
    ("Audio2Stream", 0x88): "Audio2Engine", ("Audio2Control", 0x20): "Audio2Engine", ("Audio2SelectorControl", 0x20): "Audio2Engine",
    ("AppleUSBAudioEngine", 0x1c0): "Audio2SelectorControl",
    ("IOSlaveEndpoint", 0x48): "IOSlaveProcessor",
    ("AppleH6CamInUserClient", 0xd8): "AppleH6CamIn", ("AppleH6CamIn", 0xb0): "IOCommandGate", ("AppleH6CamIn", 0xf8): "IOSurfaceRoot",
    ("AppleDPDisplayPowerController", 0xb0): "IODPController", ("AppleDPDisplayPowerController", 0xb8): "IOCommandGate",
    ("AppleDPDisplayPowerController", 0xc8): "AppleARMIICDevice", ("AppleDPDisplayPowerController", 0xd8): "IOTimerEventSource",
    ("AppleAgileDPDisplaySACController", 0xb8): "IOCommandGate", ("AppleAgileDPDisplaySACController", 0xc0): "AppleAgileDPDisplay",
    ("AppleAgileDPDisplaySACController", 0xd0): "IONotifier",
    ("AppleAgileDPDisplay", 0x410): "IODPLinkRateRangeTable", ("AppleAgileDPDisplay", 0x428): "IODPAgileLinkRateTable",
    ("IOMikeyBusController", 0x2f8): "IOMikeyBusDockPort", ("IOMikeyBusPort", 0x90): "IOMikeyBusDevice", ("IOMikeyBusBulkPipe", 0x78): "IOCommandGate", ("IOMikeyBusDevice", 0xa0): "IOCommandGate",
    ("IOMikeyBusBulkPipeUserClient", 0xd8): "IOMikeyBusBulkPipe",
    ("AppleCS46L0xDevice", 0xc8): "IOMikeyBusBulkPipe", ("AppleCS46L21Device", 0xb8): "IOMikeyBusBulkPipe",
    ("AppleCS46L0xDevice", 0x370): "AppleMikeyBusCSMikey", ("AppleCS46L0xDevice", 0x378): "AppleCS46L0xAudio",
    ("AppleEmbeddedAudio", 0x140): "AppleEmbeddedAudioButtons", ("AppleCS42L81Audio", 0x240): "AppleCS42L81Mikey",
    ("AppleARMIISAudioDevice", 0x140): "AppleARMIISDevice",
    ("AppleUSBNetworkingCommand", 0x28): "IODMACommand",
    ("AppleAD7147A", 0xc8): "AppleARMIICDevice", ("AppleUSBEthernetDeviceCommandPool", 0x28): "IOCommandGate",
}
SLOTS = {("AppleEmbeddedAudio", 0x5a0): "AppleEmbeddedAudioButtons", ("IOSlaveProcessor", 0x540): "IOCommandGate", (PROCESSOR, 0x548): "AppleOscarEndpoint",
         ("AppleUSBAudioDevice", 0x580): "IOCommandGate", ("AppleUSBAudioDevice", 0x828): "AppleUSBAudioControlInterface",
         ("AppleUSBAudioDevice", 0x608): "OSArray", ("AppleUSBAudioDevice", 0x960): "OSArray",
         ("IOMikeyBusDockPort", 0x5b0): "IOAccessoryManager", ("IOSurfaceRoot", 0x550): "IOSurface", ("IOSurfaceRoot", 0x558): "IOSurface",
         ("IOSurface", 0xc8): "IOMemoryDescriptor"}       # 虚函数返回什么
CALLS = {
    **_at("AppleOscarCMAUserClient", 0x83ffea0),
    **_at("AUAConfigurationDictionary", 0x8259e88), **_at("AUAControlDictionary", 0x8267d3c), **_at("AUAStreamDictionary", 0x8267de4),
    **_at("AUAEndpointDictionary", 0x826baac), **_at("Audio2SelectorControl", 0x8247040, 0x827d350), **_at("Audio2ToggleControl", 0x827da88),
    **_at("Audio2LevelControl", 0x827dd68), **_at("OSArray", 0x8256740), **_at("OSDictionary", 0x8277fb4, 0x82780fc),
    **_at("OSData", 0x8260610, 0x82614f4, 0x82620fc, 0x82632cc, 0x826475c, 0x82658ac, 0x8266aa8),
    **_at("AppleEmbeddedAudio", 0x7df9158, 0x7df8fa4), **_at("OSCollectionIterator", 0x814eee8), **_at("IOService", 0x814f048), **_at("IOAVValueSet", 0x814cc8c),
    **_at("IODPSACAggressorTable", 0x81520c8), **_at("IODPLinkRateRangeTable", 0x8151bf8),
}
EXTERNAL = {**_at("OSArray", 0x7de3ca0), **_at("OSDictionary", 0x7de3e38), **_at("IOAudio2Device", 0x7e7ddd8)}
SITES = {
    **_at("IOCommandGate", 0x83f0394, 0x81a9888), **_at("AppleOscarEndpoint", 0x83f12c4, 0x83f1328), **_at("AppleARMIICDevice", 0x814f184, 0x814f258),
    **_at("IOHIDEventService", 0x7dd52f0), **_at("IOMikeyBusBulkPipe", 0x7e736d0, 0x7e736ec),
    **_at("IOPDPInterface", 0x81aef1c), **_at("IOUSBHostInterface", 0x81a9bc4),
    **_at("Audio2SelectorControl", 0x8245efc, 0x8245f14), **_at("IOMemoryDescriptor", 0x8286480, 0x8287438),
    **_at("OSArray", 0x824e580, 0x82501b4, 0x824f1bc, 0x825f0f0, 0x825f154, 0x825f18c, 0x825f708, 0x8271b18, 0x8271c88, 0x8249468,
          0x82553f4, 0x8255430, 0x825545c, 0x8255498, 0x82554c4, 0x8255500, 0x825552c, 0x8255568, 0x8255594, 0x82555d0, 0x82555fc, 0x8255638),
    **_at("IOUSBHostInterface", 0x8251cd4, 0x8251e38, 0x8251ec8), **_at("AppleUSBAudioStream", 0x826e098),
    **_at("AppleUSBAudioEngine", 0x8251f50, 0x8251b74, 0x8251cf0, 0x8251d7c, 0x8251dd4, 0x8251e10, 0x8251e54, 0x8251ee8, 0x82520b4, 0x8246b68, 0x8244770),
    **_at("OSData", 0x8263bc8, 0x826a6ec, 0x826a8a0, 0x826a9a0),                                # 从数组里取出来的 USB 描述符
}
KEPT = {
    "IOUSBHostPipe": {52: 56},                                    # 旧格式的等时传输：新内核里是转成新格式再走新接口的那个
    "IOUSBDeviceController": {201: 204, 202: 206, 203: 207},
    "AppleARMIISDevice": {185: 186, 186: 188, 188: 198},
}


# 相机的每帧记录（C 结构）里存的图层，和取它们的地方；新内核里 IOSurface 几乎没有虚函数了，认漏一处就调错
LOADS = _at("IOSurface", 0x83c9c2c, 0x83c9c3c, 0x83c9c54, 0x83c9d4c, 0x83c9d5c, 0x83c9d74, 0x83cf0bc, 0x83cf110, 0x83cf128, 0x83cf140, 0x83cf158, 0x83cf170,
          0x83cf188, 0x83cf1a0, 0x83cf1b8, 0x83cf36c, 0x83cf384, 0x83cf39c, 0x83cf3b4, 0x83cf448, 0x83cf4a4, 0x83cf4c4, 0x83cf4d4, 0x83cf4e8,
          0x83d248c, 0x83d24b0, 0x83d24d0, 0x83d24e0, 0x83d24f4, 0x83d3718, 0x83d3764, 0x83d377c, 0x83d47ac, 0x83d4804, 0x83d481c, 0x83d3fa4,
          0x83d3fc0, 0x83d4018, 0x83d4040, 0x83d4058, 0x83d4078, 0x83d40c8, 0x83d736c, 0x83d86a4, 0x83d85c8, 0x83d9480, 0x83d94d4)
SITES |= {
    **_at("IOSurface", 0x83d6f4c, 0x83d6f5c, 0x83d6f70, 0x83d6fd0, 0x83d6fe0, 0x83d6ff4, 0x83d7258, 0x83d7268, 0x83d727c, 0x83d72e4, 0x83d72f4, 0x83d7308,
          0x83d7400, 0x83d7410, 0x83d7424, 0x83d8418, 0x83d8428, 0x83d843c, 0x83d84dc, 0x83d84ec, 0x83d8500, 0x83dc070, 0x83dc080, 0x83dc094,
          0x83dc0f8, 0x83dc108, 0x83dc11c, 0x83d9398, 0x83d85d0, 0x83d85e0, 0x83d85f4),
    **_at("IOMemoryDescriptor", 0x83c9c10, 0x83c9d30, 0x83cc994, 0x83cca50, 0x83cb38c, 0x83cb4c8, 0x83d6f28, 0x83d6fac, 0x83d7234, 0x83d72c0, 0x83d734c, 0x83d73dc,
          0x83d83f4, 0x83d84b8, 0x83d85a8, 0x83d8684, 0x83dc04c, 0x83dc0d4, 0x83db3c4),
    **_at("AppleH6CamInUserClient", 0x83ce85c), **_at("AppleARMIODevice", 0x83d0100, 0x83d0118, 0x83d0180, 0x83d0198),
}
KEPT_NOW = {16: {"IOAccessoryManager": {167: 180}}, 17: {"IOAccessoryManager": {167: 196}, "IOAudio2Device": {173: 174}, "IOUSBDeviceController": {174: 177, 192: 195, 193: 196, 201: 205, 202: 207, 203: 209}}}        # 17 在 197、208 各插了一个

# IOSurface：prepare、complete（对着 A8X 相机驱动直接调的那两个认的）；“要不要先占好页”的标志，17 收进了位域 +0x3b0 的第 11 位
SURFACE = {16: {66: 0x6711960, 67: 0x6711b0c}, 17: {66: 0x6687da0, 67: 0x6687f64}}
PREALLOC = {17: {0xfffffff0083d3efc: (0x39480508, (0x394ec508, 0x121d0108))}}

SITES |= {
    **_at("IODMACommand", 0x83cf098, 0x83d6f00, 0x83d6f84, 0x83d83cc, 0x83d8490, 0x83d857c, 0x83d8658, 0x83dc024, 0x83dc0ac),
    **_at("OSData", 0x83cf080, 0x83cf504, 0x83d8784, 0x83d87b0, 0x83d87f0, 0x83d8834), **_at("OSSet", 0x83d22d4, 0x83d23d0),
    **_at("OSData", 0x83cc1d4, 0x83d4874, 0x825ef68, 0x825f4e4),
    **_at("Audio2Stream", 0x8277fac, 0x8277fd4, 0x82780f8, 0x8278b44, 0x8278b8c, 0x8278bf8, 0x8278c40, 0x827a294, 0x827a2dc, 0x827acd0, 0x827ad70),
    **_at("Audio2Control", 0x827eae0), **_at("IOMemoryDescriptor", 0x83d07a8, 0x83d07fc), **_at("IOMemoryMap", 0x83d47ec, 0x83d66f0), **_at("IOSurface", 0x83d9488, 0x83d2494, 0x83d74d4, 0x83d789c, 0x83d7d48),
}

# 17 自己的内核里没有这几个驱动可以对照，对象类型全部写明（16 也一样成立）
HSIC = _ + "usb.hsic.cellular"
RECEIVERS |= {
    HSIC: {**_of("IONetworkInterface", 0x81a9e3c, 0x81aa848, 0x81affd8, arg=1), 0xfffffff0081b15b8: {0: "IONetworkInterface", 1: "IONetworkController"}},
    "com.apple.driver.AppleEmbeddedAudio": _of("AppleEmbeddedAudio", 0x7df1c54),
}
RECEIVERS[_ + "AppleCS42L81Audio"] |= _of("AppleCS42L81MikeyBus", 0x7e85a58)
FIELDS |= {
    **{(c, o): "IOUSBHostPipe" for c in ("AppleUSBHSICCellularInterface", "AppleUSBHSICPDP", "AppleUSBHSICQMAP") for o in (0x98, 0xa0)},
    **{("AppleUSBHSICPDP", o): "IOBufferMemoryDescriptor" for o in (0xe8, 0xf0)}, **{("AppleUSBHSICQMAP", o): "IOBufferMemoryDescriptor" for o in (0x228, 0x230, 0x238)},
    ("AppleUSBHSICCellularController", 0x158): "IONetworkInterface",
    ("AppleARMDMAAudioDevice", 0x108): "AppleARMDMAAudioDevice", ("AppleCS42L81Audio", 0x218): "AppleCS42L81MikeyBus", ("AppleCSSPIAudio", 0x1a8): "AppleARMSPIDevice",
    ("IOMikeyBusPort", 0xb0): "IOTimerEventSource", ("AppleEmbeddedButtonController", 0xd8): "IOService",
}
SITES |= {
    **_at("AppleUSBHSICCellularController", 0x81ae7a8, 0x81aefd8, 0x81af6a8, 0x81b03b8, 0x81b0500, 0x81b08d8, 0x81b0ea8),
    **_at("IOWorkLoop", 0x7de7e0c), **_at("AppleEmbeddedAudioButtons", 0x7ded608), **_at("AppleARMDMAAudioDevice", 0x7df2560), **_at("AppleEmbeddedAudio", 0x7e00c10, 0x7e00c48), **_at("AppleEmbeddedAudioDevice", 0x7ded824),
    **_at("AppleARMIISDevice", 0x7e80c68, 0x7e80c88, 0x7e80d1c, 0x7e86130, 0x7e870c0), **_at("IOMikeyBusDockPort", 0x7e85d9c), **_at("AppleCS42L81MikeyBus", 0x7e8197c, 0x7e81a74, 0x7e81b3c),
    **_at("IOCommandGate", 0x7e77770, 0x7f3bd78), **_at("IOTimerEventSource", 0x7e7b788), **_at("OSDictionary", 0x7e04420),
}
LOADS |= {**_at("AppleEmbeddedAudio", 0x7df1c68), **_at("IOSurface", 0x83cbb40)}
# 相机里的图层都写在上面了，剩下没写类型的调用都不是它们（16 有原生相机驱动对照，逐处都不是）
ABSENT = {CAMERA: {"IOSurface", "IOSurfaceSharedEvent", "IOSurfaceSharedEventNotificationPort", "IOSurfaceSharedEventReference", "IOSurfaceSharedEventNotification", "IOSurfaceSendRight"},
          _ + "AppleEmbeddedAudio": {"IOHIDElementPrivate"}}                                       # 那两处是从数组里取第一个
TRANSFER = "传输描述用的普通结构（数据在 +0x20、回调在 +0x128），不是内核对象"
SETTLED = dict.fromkeys((0xfffffff000000000 | a for a in (0x83fec50, 0x83fec54, 0x83fec5c, 0x83fedd4, 0x83feddc, 0x83fedf0, 0x83fedf4, 0x83fedfc,
                                                                  0x8401650, 0x8401654, 0x840165c, 0x84016f4, 0x84016f8, 0x8401700)), TRANSFER)
# 按引导留下的数据建内屏时序：新内核的“按结构体创建”多收一个“是不是虚拟时序”，12 固定是 0（旁边长得几乎一样、只收两个参数的那个读的是 EDID，别认错）
TIMING = {DISPLAY: {0xfffffff00814cc88: ((0x52800021, 0x52800002), 0)}}
HOOKS = {16: TIMING,
         17: {**TIMING, OSCAR: {0xfffffff0083f8f14: (WORK_LOOP, 0)},                   # 同 SmartIO：17 的 +0x90 不再是工作循环
              # 17 把“枚举完成”做成 USB 设备端基类的虚函数（槽 197）：按当前速率重排可用配置、更新设备描述符。12 没有这一步，读完速率接着调
              C.USB: {0xfffffff0082ccdc0: ((load(8, 19, 0), load(8, 8, 8 * 197), 0xaa1303e0, 0xd63f0100, load(0, 19, 0x3a8)), 0)}}}
HOOKED = {17: {a: "整条换掉了，见 HOOKS" for b, rows in HOOKS[17].items() if b != DISPLAY for a in rows}}
# 17 加的“最低速率”（槽 208，基类默认 0）：自带驱动返回 1（全速），照样顶上，用 AppleEmbeddedUSB 里现成的 mov w0, #1; ret
NEW_SLOTS = {17: {"IOUSBDeviceController": {208: 0xfffffff0067714d4}}}

DP_LINK = ("own", 0xfffffff0081581fc)                              # 只有 A7 的 DP 控制器实现了它，新内核的基类里没有这个虚函数
EXTENT = {0xfffffff0087f9630: 0x24}                               # USB 麦克风的 9 个采样率，后面紧跟别的数据
DP_SERVICE = {250: 256, 251: 257, 254: 263, 255: 264, 256: 265, 257: 266}      # 按 16.7.16 原生的 AppleDPDisplay 虚表对的；252 没了
KEPT |= dict.fromkeys(("IOAVService", "IODPService"), DP_SERVICE)
SETTLED_CALLS = {0xfffffff0083d9e44: "三个候选都是函数地址，不是虚表偏移"}
SKYWALK = {178: (0x7e88f14, 0x7e89214, 0x7e89250, 0x7e89160, 0x7e88a34, 0x7e8961c, 0x7e887a0, 0x7e89374, 0x7e89404), 187: (0x7e8886c,)}      # AppleIPAppender 调 IOSkywalkNetworkInterface 的槽（12 的内核里没有它的虚表，推不出）
SKYWALK_NOW = {16: {178: 176, 187: 187}, 17: {178: 176, 187: 187}}
SERVICE_DEVICE = {16: (0x440, 296), 17: (0x440, 296)}                               # IODPService 里 IODPDevice 的位置、原来由 IODPService 槽 360 转发过去的那个槽

# 函数体改过、配不上的系统函数，逐个对着函数体认的
MANUAL = {16: {
    0x7e2a040: 0x5ee4e74, 0x7e2a064: 0x5ee4e98, 0x7e2a088: 0x5ee4ebc, 0x7e2a0a8: 0x5ee4f3c, 0x763de5c: 0x71ea48c, 0x7be6c6c: 0x76aac24,
    0x7be9090: 0x76acb2c, 0x7c762a8: 0x7745884, 0x7c7cd5c: 0x774b4c4, 0x7d638dc: 0x65402d4, 0x7d63c1c: 0x65407b4, 0x7de1828: 0x6554ae4,
    0x7de1848: 0x6554b8c, 0x7de3d14: 0x65576d8, 0x7de405c: 0x6557b1c, 0x7e0edd0: 0x5fe1c40, 0x7e0f798: 0x5fe29cc, 0x7e102ac: 0x5fe32d4,
    0x7e115d4: 0x5fe43d0, 0x7e11bb0: 0x5fe4854, 0x7e12530: 0x5fe4fb4, 0x7e12bb8: 0x5fe54e4, 0x7e5a3bc: 0x5f5e460, 0x7e5b30c: 0x5f5fdd0,
    0x8115ac0: 0x65804ac,
}, 17: {                                                             # 17 没有原生驱动可以借道，经 16 那份转过来再对函数体
    0x763de5c: 0x71fcf20, 0x7ae82c8: 0x75f27fc, 0x7be6c6c: 0x76e5e78, 0x7c0b8e4: 0x770e680, 0x7c762a8: 0x778304c, 0x7c7cd5c: 0x7788cd4,
    0x7d465a0: 0x64ad108, 0x7d638dc: 0x64af2c4, 0x7d63a60: 0x64af5b8, 0x7d63c1c: 0x64af79c, 0x7d63c24: 0x64af7a4, 0x7de1828: 0x64c3ae4,
    0x7de1848: 0x64c3b8c, 0x7de405c: 0x64c6c54, 0x7e0f798: 0x5efee34, 0x7e115d4: 0x5f00840, 0x7e11bb0: 0x5f00cc0, 0x7e12530: 0x5f0141c,
    0x7e12bb8: 0x5f01948, 0x7e2a040: 0x5dda3e0, 0x7e2a064: 0x5dda404, 0x7e2a088: 0x5dda428, 0x7e5a3bc: 0x5e67650, 0x7e5b30c: 0x5e68fec,
    0x8115ac0: 0x64ef9b4, 0x7be9090: 0x76e7db8, 0x7c0b7d8: 0x770e608, 0x7de3d14: 0x64c6804, 0x7e0edd0: 0x5efe0b4, 0x7e102ac: 0x5eff744,
}}

# USB 设备端的“软断开”：新内核单独拆成基类的纯虚函数（槽 175），12 里是槽 195 的前半段（后半段定时重连），照那半段写
CONTROLLER = {16: (0x1d0, 0x2d8), 17: (0x1c8, 0x308)}                                 # 启用标志、寄存器基址在搬过来的类里的位置


def disconnect(version):
    active, registers = CONTROLLER[version]
    ldr = lambda rt, rn: 0xf9400000 | registers // 8 << 10 | rn << 5 | rt
    return dict(words=[0x39400008 | active << 10, 0x34000268, 0xa9be4ff4, 0xa9017bfd, 0x910043fd, 0xaa0003f3, ldr(8, 0), 0xb94e0109, 0x360000e9, 0xb94e0109, 0x121f7929,
                       0xb90e0109, 0x52800140, 0x94000000, ldr(8, 19), 0xb9480509, 0x321f0129, 0xb9080509, 0xa9417bfd, 0xa8c24ff4, 0xd65f03c0],
                calls={13: 0xfffffff007c282d0}, slots={"AppleSynopsysOTGDevice": {175: 0}})


def words(version):
    where, slot = SERVICE_DEVICE[version]
    calls = {a: lambda x, s=SKYWALK_NOW[version][old]: x & ~0x3ffc00 | s << 10 for old, sites in SKYWALK.items() for a in sites}
    display = {0x814c99c: (0xf9400268, load(8, 19, where)), 0x814c9a0: (0xf945a108, (load(8, 8, 0), load(8, 8, 8 * slot))), 0x814c9ac: (0xaa1303e0, load(0, 19, where))}
    page = 0x88e8000 - 0x7e04000 >> 12
    again = {0x7e0446c: (0xd503201f, 0x90000000 | (page & 3) << 29 | page >> 2 << 5 | 8)}      # 一条 adrp 管两个全局变量，新内核里不在同一页：第二个前面的 nop 换成再取一次
    # USB 设备端遍历端点数组（12 在 0x1f0）的两个循环：偏移写成下标 0x3e 再乘 8，引擎看不出是字段，按寄存器基址挪的距离改
    first = 0x3e + (CONTROLLER[version][1] - 0x2d0) // 8
    index = {0x82caf20: (0x321f13f4, 0x52800014 | first << 5), 0x82caf38: (0xd100f688, 0xd1000288 | first - 1 << 10),
             0x82d0ea0: (0x321f13f4, 0x52800014 | first << 5), 0x82d0ed8: (0xd100fa89, 0xd1000289 | first << 10)}
    return {0xfffffff000000000 | a: x for a, x in ({a: (None, f) for a, f in calls.items()} | display | again | index).items()}


# 新内核里换了 kext 的类：I2S 那一套从 AppleARMPlatform 拆了出去
KEPT_IN = dict.fromkeys(("AppleARMIISController", "AppleARMIISDevice", "AppleARMIISCommand", "AppleARMFunctionIISActive"), _ + "AppleIISController")


def apply(out, version):
    merge = lambda name, more: out.__setitem__(name, {**out.get(name, {}), **more})
    out["ORDER"] = [*ORDER, *C.USB_FUNCTIONS, *out["ORDER"]]
    out["REPLACED"] = frozenset({*out.get("REPLACED", ()), C.USB})                          # 新内核自带的只会描述符 DMA，见 common.py
    merge("RECEIVER_SEEDS", RECEIVERS)
    merge("FIELD_SEEDS", FIELDS)
    merge("SLOT_RET", SLOTS)
    merge("CALL_SEEDS", CALLS)
    merge("EXT_RET", EXTERNAL)
    merge("SITE_SEEDS", SITES)
    merge("LOAD_SEEDS", LOADS)
    merge("SETTLED_CALLS", SETTLED_CALLS)
    merge("SETTLED", SETTLED | HOOKED.get(version, {}))
    merge("HOOKS", {b: {**out.get("HOOKS", {}).get(b, {}), **rows} for b, rows in HOOKS.get(version, {}).items()})
    merge("EXTENT", EXTENT)
    merge("WORDS", words(version) | PREALLOC.get(version, {}))
    kept = out.get("KEPT_VSLOTS", {})
    merge("KEPT_VSLOTS", {cls: {**kept.get(cls, {}), **rows} for cls, rows in (KEPT | KEPT_NOW.get(version, {})).items()})
    merge("KEPT_IN", KEPT_IN)
    merge("NEW_SLOTS", NEW_SLOTS.get(version, {}))
    merge("MANUAL", {0xfffffff000000000 | a: 0xfffffff000000000 | b for a, b in MANUAL.get(version, {}).items()})
    out["NATIVE"] = NATIVE[version]
    out["ABSENT"] = {**out["ABSENT"], **{b: out["ABSENT"].get(b, set()) | v for b, v in ABSENT.items()}}
    names, late = out["LATER"]
    out["LATER"] = names, lambda: later(late(), version)


def later(out, version):
    out["FIELD_SEEDS"] = {**out["FIELD_SEEDS"], **FIELDS}
    out["GRAFTS"] = {**out["GRAFTS"], C.USB: disconnect(version)}
    out["DIRECT"] = {**out["DIRECT"], (C.DP, 197): DP_LINK, **{("IOSurface", i): 0xfffffff000000000 | f for i, f in SURFACE[version].items()}}
    out["GONE_SLOTS"] = {**out["GONE_SLOTS"], **{c: {*out["GONE_SLOTS"].get(c, ()), 252} - set(DP_SERVICE) for c in ("IOAVService", "IODPService")}}
    return out
