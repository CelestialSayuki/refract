"""J72 / iOS 13 的移植配置：两个内核，和引擎推不出来、人工核实过的事实。引擎在 patches/lib/epitaxy/classes，各表的用法见 port.EMPTY 和用到它的模块。

地址都是 12.5.8 内核里的，除非另写。
"""
import os

from core import firmware
from patches.shared.impl.carry import kernel12
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy.classes.enums import Enum

NAME = "j72-ios13"
K12_PATH = "j72-16H88/kernel.raw"
K13_PATH = "j96-17H35/kernel.raw"
# 哪台 A7：驱动代码都从 J72 的内核搬（地址按它写的），别的机型的内核只差触摸参数这类匹配信息，从它自己的内核取
BOARD = os.environ.get("REFRACT_BOARD", "j72")
PERSONALITY_SOURCE = None if BOARD == "j72" else f"{BOARD}-16H88/kernel.raw"
CTOR12 = 0xfffffff007bdcaac
CTOR13 = 0xfffffff0075b846c
PURE12 = 0xfffffff007c0740c
IOSERVICE_N12 = 167
SLOT_SHIFT = 1

# J72（iPad Air 蜂窝，A7）要搬的全部 kext，基类在前（家族成员连续放）。pptp 不搬。
ORDER = ["pmgr", "com.apple.driver.AppleS5L8960XCLPC", "com.apple.driver.AppleS5L8960XSmartIO",
             "com.apple.driver.AppleD2089PMU",   # USB：13 自带的 AppleUSBHostT7000 里就有 AppleS5L8960XUSBEHCI（IONameMatch usb-ehci,s5l8960x，与 A7 的 DT 一致），
                                                  # 是 12 同名驱动的 13 版；12 的 AppleUSBHostS5L8960X 直接用 13 的 AppleUSBEHCI 基类字段（[this+0x430] 等 12/13 语义已不同），搬不对，不再移植
             "com.apple.driver.AppleSamsungMIPIDSI", "com.apple.driver.AppleSamsungDPTX", "com.apple.driver.AppleH6ADBE0",
             "com.apple.driver.AppleMAX98711Amp", "com.apple.driver.AppleVXE380",
             "wlan", "com.apple.driver.AppleBasebandN51", "com.apple.iokit.IOAcceleratorFamily", "com.apple.AGXFirmwareKextG3",
             "com.apple.AGXG3"]


FAMILIES = {
    "com.apple.driver.AppleD2089PMU": dict(                     # 看门狗子类的基类 AppleARMWatchDogTimer 13 里没有，作为虚拟 kext 一起搬
        members=["com.apple.driver.AppleARMWatchDogTimer", "com.apple.driver.AppleD2089PMU"],
        rename_classes=[], rename_bundles={},
        depends={"com.apple.driver.AppleD2089PMU": ["com.apple.driver.AppleARMWatchDogTimer"]}, suffix="A7",
    ),
    "wlan": dict(
        members=["com.apple.driver.AppleBCMWLANCoreLegacy", "com.apple.driver.AppleBCMWLANBusInterfaceHSIC",
                 "com.apple.driver.AppleBCMWLANBusInterfaceHSICShim", "com.apple.driver.AppleBCMWLANHSICDevice"],
        rename_classes=[], rename_bundles={}, depends={}, suffix="A7",
    ),
    "pmgr": dict(
        members=["com.apple.driver.ApplePMGR", "com.apple.driver.AppleS5L8960XPMGR", "com.apple.driver.AppleS5L8960XSOCTuner"],
        rename_classes=[], rename_bundles={},
        depends={"com.apple.driver.AppleS5L8960XPMGR": ["com.apple.driver.ApplePMGR"],
                 "com.apple.driver.AppleS5L8960XSOCTuner": ["com.apple.driver.ApplePMGR"]},
        suffix="A7",
    ),
}

A_FAMILIES = ("com.apple.driver.ApplePMGR",)    # 整族按 12 搬（family_spec 的 pmgr 家族）；IOAcceleratorFamily2 与 family_build 一致按保留 13 处理

# 12 的某个 kext 里 13 已经没有的类：把它在 12 里的那一段代码当成一个独立的"虚拟 kext"搬（13 的同名 kext 没有它，类得连代码一起带）。
# 虚拟 kext 只能按名字取（stub/kexts[名字]），不出现在 kexts 的遍历里，所以全局的归属/数据对应分析不受影响。
VIRTUAL = {
    "com.apple.driver.AppleARMWatchDogTimer": dict(
        parent="com.apple.driver.AppleARMPlatform", lo=0xfffffff007d56158, hi=0xfffffff007d57590,
        note="AppleARMWatchDogTimer（12 的 0x500 大小，13 的 AppleARMPlatform 里没有）；AppleD2089PMUWatchDogTimer 继承它。"
             "范围 = 构造函数到最后一个元类函数（下一个类 0x740c e20 的构造从 0x7d57590 起）"),
}


# 合成进 KC 但不让它参与匹配：personalities 清空、不标 Root，内核不会去加载它（依赖它的 kext 也就加载不起来）。
# 用来把已知会崩的驱动先摘掉，走通启动主线；修好一个删一个。
NO_MATCH = {
}


# 13 里直接用的 kext（不移植）的 IONameMatch 补充：A8 的 OHCI 节点叫 usb-ohci,t7000，A7 叫 usb-ohci,s5l8960x，两者同一套 OHCI 硬件，类 AppleT7000USBOHCI 按 A7 节点名也要匹配上。
NAME_MATCH_ALIASES = [("usb-ohci,t7000", "usb-ohci,s5l8960x")]


# 只是日志/采集的函数，没有核实过的对应就接到 `mov w0,#0; ret`（13 里的 _pmap_in_ppl）。
# corecapture 的变参日志包装被各驱动成百上千处调用；IOAVFamily 0x811de58 是日志函数，13 在最前面多了级别、阈值两个参数，不能直接接过去。
NOOP_OWNERS = {"com.apple.driver.corecapture"}

NOOP_ADDRESSES = {0xfffffff00811de58}
KNOWN_META = {0xfffffff0088e5158: "IOService"}                      # 内核里按构造调用点找不到的父元类

# 保留基类的 12→13 虚槽，自动对齐配错或配不出，逐个对照两边槽函数代码核实的（自动推得出的不写）。改写侧（槽偏移）与虚表重建侧（重写函数放哪个槽）共用。
KEPT_VSLOTS = {
    "IOMobileFramebuffer": {270: 229, 335: 296, 336: 299},
    "IO80211Controller": {254: 255, 258: 261, 280: 284, 286: 294},      # 13 的 262 是新增的 SkywalkRequest
    "IOGraphicsAccelerator2": {191: 192},
    "IOAccelFIFOChannel2": {25: 26},
    "IOUSBHostIOSource": {31: 32},                          # io() 异步/同步；13 在 33 插了带时间戳的重载，32 起 +3（按完成回调存进请求结构的位置区分）
    "IOUSBHostPipe": {30: 31, 31: 32},
    "IODPDevice": {280: 283},                               # 13 在 282 插了一个
}


# 两边没有配上的函数访问、票推不出来的字段：{类: [(12 偏移, 13 偏移, 宽度)]}
FACTS = {
    "IOGraphicsAccelerator2": [(0x1dc, 0x1f0, 4), (0x1e0, 0x1f4, 4),    # gartMapIn/OutBytesPerSample：写性能统计的函数里按字符串键对照
                               (0xbb4, 0xc2c, 4)],                      # 紧跟 0xbb0→0xc28 的同一组计数
    "AppleARMRTC": [(0xdc, 0xe4, 4)],                                   # 12 的 AppleD2089PMURTC 与 13 的 AppleD2207PMURTC 同一个函数对照
    "IOAccelCommandQueue2": [(0x560, 0x5a0, 8)],                        # 0x530–0x558 一段的末尾，13 删的是它后面的 0x568
}


# 单条取槽指令的接收者（类型流在这里合流成不明，按上下文核实）
SITE_SEEDS = {0xfffffff000000000 | a: c for a, c in {
    0x87463f8: "AGXInvalidChannel",                        # new 之后的 init 虚调用
    # 命令队列 +0x630/+0x650/+0x670 是 TA/3D/CL channel 数组
    0x8753cac: "AGXTAChannelG3_B0", 0x87560ec: "AGXTAChannelG3_B0", 0x8756100: "AGXTAChannelG3_B0",
    0x8753ce0: "AGX3DChannelG3_B0", 0x8756134: "AGX3DChannelG3_B0", 0x8756148: "AGX3DChannelG3_B0",
    0x8753d14: "AGXCLChannelG3_B0", 0x875617c: "AGXCLChannelG3_B0", 0x8756190: "AGXCLChannelG3_B0",
    0x8468838: "IOUSBHostDevice",        # HSICDevice 的 provider：getDeviceDescriptor()->bNumConfigurations（[+0x11]）
    0x801a4bc: "AppleBCMWLANIO80211VirtualInterface",      # 同一对象刚读过 +0x22c
    0x805d330: "AppleBCMWLANIO80211VirtualInterface",      # new 之后的 init 虚调用
    0x806780c: "AppleBCMWLANProximityInterface",           # new 0xa00 之后的 init 虚调用
    0x80699ac: "AppleBCMWLANCore", 0x80ae8ac: "AppleBCMWLANCore",                      # 槽 274，(x, &out) 同一形式
    0x806dd34: "AppleBCMWLANCore", 0x806fd7c: "AppleBCMWLANCore", 0x806ff84: "AppleBCMWLANCore",   # Commander [+0xd8]，候选里槽 217 除虚拟接口外都是 +1
    # 总线接口（Commander[+0xd8]，自有槽 +1），不是 IO80211 虚拟接口（13 在 182 插了一个，槽 181 起 +2）
    **{a: "AppleBCMWLANBusInterface" for a in (
        0x7fe98b0, 0x7ff41a8, 0x7ff41c0, 0x7ff41e0, 0x7ff41e8, 0x7ff4210, 0x7ff4228, 0x7ff4248, 0x7ff4250, 0x7ffc114,
        0x7ffc12c, 0x7ffc14c, 0x7ffc154, 0x8057154, 0x800de40, 0x800de78, 0x8014e14, 0x8014e38, 0x8014e8c, 0x8014eb8,
        0x8014eec, 0x8027d78, 0x8027d90, 0x8027db0, 0x8027db8, 0x802d2dc, 0x802d2f0, 0x802d378, 0x802e624, 0x8051bec,
        0x8051cc0, 0x8051ce8, 0x8051d10, 0x8051e40, 0x8051eb8, 0x805c768, 0x805c780, 0x805c7a0, 0x805c7a8, 0x805cae0,
        0x805caf8, 0x805cb18, 0x805cb20, 0x8066d9c, 0x8066e7c, 0x806bdc0, 0x806bddc, 0x806e408, 0x806e444, 0x806e488,
        0x806e4c4, 0x806e594, 0x806e5d0, 0x806e65c, 0x806e698)},
    # DPTX：this 就是控制器（同一对象读 +0x1b0/+0x368，或刚用它读写寄存器 0x8158fcc/0x8158b50）
    **{a: "AppleSamsungDPTXController" for a in (0x8155358, 0x815537c, 0x8155390)},
    0x8161658: "IODPDevice", 0x81616a4: "IODPDevice", 0x8161b70: "IODPDevice",             # 和控制器一起传进来的设备，槽 195
    0x80a9b6c: "IOUSBHostPipe", 0x80a9b80: "IOUSBHostPipe",      # Shim：[+0xd8]/[+0xd0]
    0x80a9db4: "IOBufferMemoryDescriptor",                 # 接口槽 194 建的缓冲区：getBytesNoCopy(0, 长度)，返回值当指针存（管道同槽参数为 0 时返回错误码）
    0x86f5840: "IOSurface", 0x86f58d4: "IOSurface", 0x8777d4c: "IOSurface",       # 槽 76 收 8 个参数并保存回调；13 在 78
    0x820ce14: "IOSurface", 0x8213e44: "IOSurface",        # ADBE0：前后读它的 +0xa4 当像素格式（0x820fb20）比较
    0x8222220: "IOSurface",                                # ADBE0：换帧前取图层的保护选项，槽 94；13 在 96，95 是“能不能显示”
    0x8161a6c: "IODPDevice",                               # 0x8161a08 的第 2 个参数，HDCP 校验（见 infer.MANUAL）
    0x815ba10: "IODPDevice",                               # 13 原版 AppleANXDPTX 同一函数：前四个调用 0x8f0/0x8e0/0x900/0x910 与这里改写后逐个相同，第五个是 0x920
    # 旧加速器家族：接收者是 IOGraphicsAccelerator（IOService 子类，新增槽 +1）。12 里没有任何 kext 派生它，这几处不会执行
    0x8711c7c: "IOGraphicsAccelerator", 0x8712754: "IOGraphicsAccelerator", 0x8715a28: "IOGraphicsAccelerator",
}.items()}


# 人工核实的接收者：函数只经函数指针表被调用（类型流推不出 this），按 12 地址指定参数的类。
# PMU 的 kern.monotonicclock* sysctl 处理函数：sysctl_oid 的 arg1 是注册函数里的 this = AppleD2089PMURTC
# （12 大小 0xf0，基类 AppleARMRTC 0xe0，13 的基类 0xe8：自有字段 0xe0/0xe8 要整体平移 8）。上机：处理函数读 [arg1+0xe0] 得 NULL → data abort。
# AGXG3 条目：与 13 自带的同源 AGXG4P 逐函数对照，参数上的字段位移只符合该类布局（加速器 +0x78/+0x98，AGXMemoryMap 自有字段 +8）。
RECEIVER_SEEDS = {
    "com.apple.AGXG3": {
        **{f: {0: "AGXAccelerator"} for f in (0xfffffff00874abd8, 0xfffffff00874ac7c, 0xfffffff00874ace8, 0xfffffff00874b17c, 0xfffffff00874b2c8)},
        **{f: {1: "AGXAccelerator"} for f in (0xfffffff008759ccc,)},
        **{f: {1: "AGXMemoryMap"} for f in (0xfffffff008757f60, 0xfffffff0087580e0,)},
        0xfffffff00874f15c: {0: "AGXAllocation"},
        # 13 的 AGXG4P 同位函数位移、或字段只有这个类装得下
        **{0xfffffff000000000 | f: {0: "AGXAccelerator"} for f in (0x874af30, 0x874b488, 0x874add8, 0x874d778)},
        **{0xfffffff000000000 | f: {1: "AGXChannel"} for f in (0x875d46c,)},
        0xfffffff00876a934: {0: "AGXGLContext"},
        0xfffffff00877e400: {0: "AGXShared"},
        0xfffffff00876a7b8: {0: "AGXGLContext"},
        # 参数管理的 init：x1 是加速器（读 0xe08/0xfbc 取块数，后面存进 [this+0x10]）。上机：没平移 → 块数读错、分配失败，命令队列建不起来，backboardd 崩
        0xfffffff008774c3c: {1: "AGXAccelerator"},
        # 事件槽里挂的是提交通道（12 大小 0x160，自有字段 0xf4/0x108/0x118/0x14c/0x150/0x158；基类 IOAccelFIFOChannel2 两代同为 0xe8，不平移）。
        # 上机：误标成 AGXResource 时 0x14c（通道类型 0/1/2）被平移，函数指针表越界 → PC alignment
        **{0xfffffff000000000 | f: {0: "AGXChannel"} for f in (0x8750988, 0x8750a58)},
    },
    "com.apple.driver.AppleBCMWLANCoreLegacy": {
        **{0xfffffff000000000 | f: {0: "AppleBCMWLANProximityInterface"} for f in (0x8066fa8,)},
        **{0xfffffff000000000 | f: {0: "AppleBCMWLANCore"} for f in (0x8016124, 0x801712c, 0x8025540)},
        **{0xfffffff000000000 | f: {1: "AppleBCMWLANCore"} for f in (0x8052b7c, 0x80558b8, 0x8055978, 0x8056fc8)},
        **{0xfffffff000000000 | f: {0: "AppleBCMWLANCore"} for f in (0x8002304, 0x8016ab0)},      # 虚槽 254（取 commandGate）
        # apple80211VirtualRequest(uint, int, IO80211VirtualInterface *, void *) 一类处理函数
        **{0xfffffff000000000 | f: {3: "AppleBCMWLANIO80211VirtualInterface"} for f in (0x7ff46e0, 0x7ff50a4)},
        0xfffffff007ff3e10: {2: "AppleBCMWLANIO80211VirtualInterface"},
    },
    "com.apple.driver.AppleMAX98711Amp": {0xfffffff0082bdbf8: {0: "AppleMAX98711Amp"}},
    "com.apple.driver.AppleD2089PMU": {
        0xfffffff00868d308: {1: "AppleD2089PMURTC"},
        0xfffffff00868d34c: {1: "AppleD2089PMURTC"},
        0xfffffff00868d424: {1: "AppleD2089PMURTC"},
    },
    # Block::init(IOService *, IOMFBSoCProfile *, BlockType)：参数 2 是 kext 私有的非 OSObject 类 IOMFBSoCProfile（基类虚表 plain@0x74f6a08，
    # 槽 20 纯虚、槽 21 缺省空实现）。推不出接收者时按"候选类映射一致"会把槽 20→21（OSObject 类的 +1），实际它不移位：
    # 上机 Block::init 调到槽 21 的缺省实现，找不到寄存器索引，ADBE0Driver 创建失败。
    "com.apple.driver.AppleH6ADBE0": {
        # 0x822a3d4(this, a1, a2, a3)：把 a2 存进 [this+0x228]，a2 是 0x8218d48 返回的私有类全局对象（plain@0x74f2ef8）。
        # 它只经虚表被调，参数类型流不下来；上机：[this+0x228] 的虚调用槽 0xe8 被当 OSObject 移成 0xf0，超出 30 槽虚表 → 取到 0 → pc=0。
        0xfffffff00822a3d4: {2: "plain@0xfffffff0074f2ef8"},
    },
}


# 人工核实的返回值类：函数返回 kext 内全局对象的地址（adrp+add+ret），对象的类型流推不出。
# ADBE0 的 0x8218d48 返回全局 IOMFB 辅助对象，虚表块 0x74f2ef8（指针 0x74f2f08）是私有非 OSObject 类（槽函数都在本 kext，没有 +1 移位）；
# 上机：引擎按"候选类映射一致"把 [this+0x10f8] 对象的虚调用槽 0x90/0x98 移成 0x98/0xa0，调到错的槽，返回 0xffffffff 后解引用 → data abort。
RET_SEEDS = {
    "com.apple.driver.AppleH6ADBE0": {
        0xfffffff008218d48: "plain@0xfffffff0074f2ef8",
    },
}


# 函数签名串里出现、但不是 OSObject 类（没有元类）的私有类名 → 12 里它的虚表（plain@…）。凭"自有方法的签名串能落到某张虚表的槽函数里"自动对应，
# 对应不出来的在这里人工给（把握中等：按签名串里的类名 + 虚表槽内容核对过）。
PLAIN_ALIASES = {
    "com.apple.driver.AppleH6ADBE0": {"IOMFBSoCProfile": "plain@0xfffffff0074f6a08"},
}


# 接收者推不出的字段访问：kext 内按偏移范围给先验位移。ADBE0 的显示类（AppleMobileADBE0/AppleCLCD/AppleH4DisplayPipe/AppleDisplayPipe）实例 37256~53872 字节，
# 其余本 kext 的类都 <1.2KB，所以偏移 ≥ 0xdb8 的字段访问只可能是这一族（接收者已知的 ≥0xdb8 访问 638 处全是这四个类）；它们共用 IOMobileFramebuffer 布局表：
# [0xdb8, ∞) 平移 -8。上机：12 里 `ldr x0,[x0,#0x10f8]`/`mov w8,#0x1103; ldrb w8,[x20,x8]` 这类接收者推不出的访问没改，读到空指针崩溃。
FIELD_PRIOR = {
    "com.apple.driver.AppleH6ADBE0": dict(lo=0xdb8, hi=0xd270, classes=["AppleMobileADBE0", "AppleCLCD", "AppleH4DisplayPipe", "AppleDisplayPipe"]),
}


# 人工核实的字段类型：存进字段的是保留类（13 原版）代码里 init 写的参数，12 里没有存的那条指令，类型流看不到。
# IOAccelTask [this+0x10] = 创建它的加速器（IOAccelTask::init 的 provider 参数，12 0x8732520 `str x22,[x19,#0x10]`，x22 = x1）。
# AGXG3 的任务类读它再取 [加速器+0x18e8]（AGXAccelerator 自有字段）；类型不明时偏移不改，上机读到 NULL → data abort（far=0x1c）。
# 其余条目：与 13 自带的同源 AGXG4P 逐函数对照得出（同一函数里经这个字段取出的指针，后续偏移在 13 里的位移只符合该类的布局）。
# 上机：AGXFirmware 的 [this+0x1a8] 是加速器，[加速器+0xfb8/0xe04] 没平移 → 固件数据段大小算成 7684 页，GART 区间放不下，GPU 固件初始化失败。
FIELD_SEEDS = {
    ("IOAVController", 0x1b0): "IODPDevice",               # 连着的显示设备：DPTX 拿它和传入的设备比较（0x815bb10），经它调 0x620/0x630（起停）
    ("IOMobileFramebuffer", 0xbb8): "IOAVVideoInterface",  # 13 的同源 AppleH7ADBE0：经它的虚槽 0x6b0..0x6e0 全部 +8
    ("IOAccelTask", 0x10): "AGXAccelerator",
    ("AppleBCMWLANCore", 0x1b98): "IO80211Interface",      # 作 IONetworkController::detachInterface（虚槽 0x6b0）的参数
    ("AppleBCMWLANCore", 0x1ba0): "AppleBCMWLANProximityInterface",        # 0x80677b0 工厂（new 0xa00 + 写 Proximity 虚表）的返回值
    ("AppleBCMWLANProximityInterface", 0x9e8): "AppleBCMWLANCore",         # 经它读 0x1d64/0x1d68/0x1d6c，只有 Core 这么大
    ("AGXEventMachine", 0x10): "AGXAccelerator",
    # 命令队列/GL 上下文当前用的 channel（加速器的工厂虚槽 0x910/0x918/0x920 建出来存进去的）
    ("AGXCommandQueue", 0x6d0): "AGXTAChannelG3_B0",
    ("AGXCommandQueue", 0x6d8): "AGX3DChannelG3_B0",
    ("AGXCommandQueue", 0x6e0): "AGXCLChannelG3_B0",
    ("AGXAccelerator", 0x300): "AGXEventMachine",
    ("AGXAccelerator", 0x150): "AGXGartG3ThruG9",          # 固件拿它和传入的 GART 比较（0x875e7f0）
    ("AGXMemoryMap", 0x88): "AGXGartG3ThruG9",
    ("AGXMemoryMap", 0x80): "AGXAccelerator",              # 0x8772c98 经它读 +0xdea
    **{("AppleBCMWLANBusInterfaceHSICShim", o): "IOUSBHostPipe" for o in (0xd0, 0xd8, 0xe0)},     # 控制/数据管道：调 io/abort/getDescriptors
    ("AGXAccelerator", 0x1260): "AGXPerfCtrSamplerPreG10",  # 0x876bd1c 新建
    ("AGXAllocation", 0xc0): "IOBufferMemoryDescriptor",
    ("AGXParameterBufferBlock", 0x30): "IOBufferMemoryDescriptor",         # 0x877ec68 存 withOptions 的返回值
    ("IOAccelDevice2", 0x108): "AGXAccelerator",          # 类型流只推到 IOService（provider 形参），但经它读 0xca0..0xcd0，超出 IOService 大小
    ("IOAccelChannel2", 0x18): "AGXAccelerator",
    ("IOAccelContext2", 0x568): "AGXAccelerator",
    ("IOAccelContext2", 0x560): "AGXShared",              # 提交 GL 命令时取它的事件（+0xe0 → 0xf8）。上机：没平移，mediaserverd 用 GL 时 data abort
    ("IOAccelCommandQueue2", 0x588): "AGXAccelerator",
    ("IOAccelCommandQueue2", 0x580): "AGXShared",          # 提交命令时经它取资源表 [+0x38/+0x40] 和加速器 [+0x48]
    ("IOAccelShared2", 0x48): "AGXAccelerator",
    ("IOAccelResource2", 0x18): "AGXAccelerator",
    ("IOAccelStatistics2", 0x10): "AGXAccelerator",
    ("IOAccelEventFence", 0x10): "AGXAccelerator",
    ("AGXPerfCtrSampler", 0x10): "AGXAccelerator",
    ("_AGXIOFenceData", 0x10): "AGXAccelerator",
    ("plain@0xfffffff007592c38", 0x18): "AGXAccelerator",
    ("IOAccelResource2", 0x88): "AGXAllocation",
    ("IOAccelResource2", 0x80): "AGXAllocation",
    ("IOAccelMemoryMap", 0x18): "AGXAllocation",
    ("AGXCommandQueue", 0x6a8): "AGXCommandBuffer",        # 0x8751e58/0x87680a8：new 0xb70 + AGXCommandBuffer 元类
    ("AGXGLContext", 0x10f0): "AGXCommandBuffer",
    ("AGXParameterManagement", 0x28): "AGXResource",
    ("AGXParameterManagement", 0x30): "AGXResource",
    ("AGXParameterManagement", 0x38): "AGXResource",
}


# 同上，按 ldr 指令地址指定读出的指针类型：基址是没有类信息的 C 结构（回调参数、统计环），字段类型表挂不上。
# 返回值类型推不出的调用（按调用点）
CALL_SEEDS = {
    0xfffffff008744568: "AGXShared",                       # 遍历共享对象链表，[+0x48]=加速器
    0xfffffff007ffbae4: "AppleBCMWLANIO80211VirtualInterface",    # 虚拟接口工厂 0x805788c
}


LOAD_SEEDS = {
    # ADBE0：[参数0+0] = 显示对象，经它读写 0xc458–0xc4a4（同 kext 里 this 上的同名字段已平移）
    **{0xfffffff000000000 | a: "AppleH4DisplayPipe" for a in (
        0x821b678, 0x821b6b4, 0x821b6e0, 0x821b708, 0x821b834, 0x821b89c)},
    **{0xfffffff000000000 | a: "AGXAccelerator" for a in (                  # 对象 [+0x10]/[+0x48] 的回指加速器，后面读 0x300/0xd48/0xd58/0x1b30/0x1b35
        0x8778a30, 0x8778b30, 0x8778b4c)},
    **{0xfffffff000000000 | a: "AppleBCMWLANCore" for a in (                # 辅助对象里回指 Core 的指针：读 0x3e4/0x646/0x650/0xe04/0x1dc8
        0x8035c0c, 0x8036fe8, 0x80392b8, 0x803f4b4, 0x804c188, 0x804ca50, 0x8062af0, 0x802da5c)},
    0xfffffff0087574a8: "AGXAllocation",
    0xfffffff00875d3b0: "AGXAllocation",
    0xfffffff00877e588: "AGXShared", 0xfffffff00877e110: "AGXShared",
    0xfffffff008778cc4: "AGXResource",                     # 渲染目标内存：刚建好存进数组的资源，后面经它取 +0x148 映射和分配对象的 IOSurface
    # 刚建好存进命令队列 channel 数组的那个
    **{0xfffffff000000000 | a: "AGXTAChannelG3_B0" for a in (0x8753f74,)},
    **{0xfffffff000000000 | a: "AGX3DChannelG3_B0" for a in (0x87540c0,)},
    **{0xfffffff000000000 | a: "AGXCLChannelG3_B0" for a in (0x8755dec,)},
}


# 保留类（13 原版）里没有符号的工厂函数：12 调用目标 → 返回对象类。
EXT_RET = {
    0xfffffff00873ef78: "AGXAllocation",                   # 加速器::newSysMemory（分配走虚槽，AGX 重载成 AGXAllocation）
    0xfffffff00872b058: "AGXResource",
    0xfffffff008729a14: "AGXResource",
    0xfffffff008726bc8: "IOAccelFIFOChannel2",             # 加速器 +0xaf0 链表的下一个：channel 析构时从这张表摘掉自己（0x871e340）
}


# (声明类, 12 槽偏移) → 返回值类：没有符号名可查的虚函数。
# IOAccelMemory 0x90 = 建映射（参数：任务, 选项），返回映射对象；[映射+0x18] = 分配对象，再取 +0xc0（13 为 0xc8）的 IOMemoryDescriptor——
# 13 自带的 AGXG4P 同形代码 16 处全部是 0xc8。
# AGXAccelerator 的工厂虚槽：实现里 new 之后写的就是这个元类。
SLOT_RET = {
    ("IOAccelMemory", 0x90): "AGXMemoryMap",
    **{("AGXAccelerator", o): c for o, c in {
        0x910: "AGXTAChannelG3_B0", 0x918: "AGX3DChannelG3_B0", 0x920: "AGXCLChannelG3_B0",
        0x968: "plain@0xfffffff007592c38",                     # 固件的寄存器/内存读写器：私有类，25 槽，不移位
        0x940: "AGXRenderTargetMemoryG3_B0", 0x948: "AGXParameterManagementPhysical", 0x960: "AGXMetaFirmware"}.items()},
}


# 人工核实的类型（按 kext）和内核函数的对应（整数键）；--write 只重写 STORE，不动这里
MANUAL = {
    **kernel12.found(13, Kernel(firmware.get(K13_PATH)).symbols()),
    "com.apple.driver.AppleSamsungDPTX": {                     # HDCP：经它调的虚槽 0x650/0x658/0x660 在 IODPDevice 里正是读写 DPCD 0x68007/0x6800c/0x68000，0x618 是"是否中继器"
        "arg:0xfffffff008161754:1": "IODPDevice",
    },
    "com.apple.AGXG3": {                                       # 出错的 channel：与 [加速器+0x1698]（AGXInvalidChannel）比较后经它调槽 48
        "arg:0xfffffff00877a5c8:1": "IOAccelFIFOChannel2",
        "arg:0xfffffff00874a3a8:0": "AGXAccelerator",          # 经 this 调虚槽 285、读 +0x1268：装得下的类里只有加速器有 350 槽（GL 上下文 224、事件机 60）
        "arg:0xfffffff008740084:1": "plain@0xfffffff00758ee68",       # 3D channel 槽 31 的参数：命令队列 +0x9a0 / GL 上下文 +0x13a0 内嵌的 3D 命令块
    },
    "com.apple.driver.AppleH6ADBE0": {
        "arg:0xfffffff008225e2c:1": "plain@0xfffffff0074f6a08",   # IOMFBSoCProfile：逐个槽号调 [vt+0xa0]
    },
    "com.apple.driver.AppleBCMWLANCoreLegacy": {
        "load:0xfffffff00806ce0c": "AppleBCMWLANCore",         # Commander[+0xc0]，同一字段在 0x806ce94 作 0x7ffe1bc 的 this，那里读的都是 Core 的字段
        **{f"load:{pc:#x}": "AppleBCMWLANCore" for pc in (       # 私有类 [+0x700] / [+0x10]（紧邻的下一个字段是 Commander），取出后读 0x2578/0x257c，只有 Core 这么大
            0xfffffff00802a564, 0xfffffff007fec3ac)},             # 同上 [+0x10]：传给 0x7ffc08c，还读 0x1a24
    },
}


ENUMS = {
    "com.apple.driver.AppleH6ADBE0": [Enum(
        "RuntimeProperty", (0xd, 0x1c, 0x1d, 0x2a, 0x5a, 0x5c, 0x5d),
        sites=(
            # 发布属性（虚槽 386）的编号参数
            0x8210004, 0x8210020, 0x8210034, 0x82100bc, 0x8210104, 0x8210140, 0x821017c, 0x82101b4, 0x82101ec, 0x8210360, 0x82103a8,
            0x8210628, 0x8210b24, 0x8210ea0, 0x8212a7c, 0x8212b20, 0x8212b34, 0x8212b48, 0x8212bb0, 0x8212c34, 0x8212c54, 0x8212df4,
            0x8212f50, 0x821a434, 0x821be14, 0x821c9a8, 0x821ca3c, 0x821d4e0, 0x821d6c0, 0x821d8b0, 0x821d8c8,
            # 0x8219f68（记录并发布色彩开关）的编号参数
            0x821bd7c, 0x821bd9c, 0x821bdac, 0x821bdcc, 0x821bddc, 0x821c500, 0x821d760, 0x821d7e0, 0x821d858, 0x821fc24,
            0x82212bc, 0x82212d4, 0x82212e0, 0x8221310, 0x822133c, 0x8221368, 0x821d424, 0x821d440,
            # 查名字
            0x8219c78, 0x821d640, 0x821e814,
        ),
        edits={
            0x8210828: (0x11016d08, 0x11018908),            # add w8,w8,#0x5b → #0x62（空闲检测器阈值）
            0x8210894: (0x11016908, 0x11018508),            # add w8,w8,#0x5a → #0x61（空闲检测器开关）
            0x82108a0: (0x121f1901, 0x12001d01),            # and w1,w8,#0xfe → #0xff：旧起点是偶数，编译器顺手抹了最低位
            0x8229a6c: (0x11015e68, 0x11017a68),            # add w8,w19,#0x57 → #0x5e（色域转换表）
            0x8213294: (0x7101911f, 0x7101ad1f),            # cmp w8,#0x64 → #0x6b（setProperties 逐项遍历的总数）
            0x821d36c: (0x7100903f, 0x71009c3f),            # cmp w1,#0x24 → #0x27
            0x821d374: (0x51003428, 0x51003828),            # sub w8,w1,#0xd → #0xe（开关范围内整体 +1）
            0x821d3b0: (0x7100c03f, 0x7100d03f),            # cmp w1,#0x30 → #0x34
            0x821d3b8: (0x7100943f, 0x7100a03f),            # cmp w1,#0x25 → #0x28
            0x821d3c0: (0x7100b03f, 0x7100c03f),            # cmp w1,#0x2c → #0x30
            0x821d3dc: (0x7100c43f, 0x7100d43f),            # cmp w1,#0x31 → #0x35
            0x821d3e4: (0x7101383f, 0x7101483f),            # cmp w1,#0x4e → #0x52
        },
        switches=((0x8212a54, 21, 0x1b, 0x2a), (0x8219f68, 1, 0xb, 0xd), (0x821a91c, 1, 1, 0xd)),
    )],
}


# 12 的带默认参数的包装在 13 没有了、调用改到主体时，在调用点前一条指令处补上默认参数：{bundle: [(指令地址, [替代指令字])]}
CALL_ARGS = {
    "com.apple.driver.AppleSamsungDPTX": [(0xfffffff00815eaf4, [0xaa1503e0, 0x52800041, 0x52800062])],   # mov x0,x21（原指令）; mov w1,#2; mov w2,#3
}


# 接口语义变了、虚调用只改槽号不够的调用点：就地换指令 {bundle: {12 地址: (原字, 新字)}}，与虚调用改写不重叠。
CODE_EDITS = {
    # 0x815b928 读驱动设置：12 逐通道循环调 (归属, 序号, &摆幅, &预加重, 0)，13 的同一个槽是一次读完 (归属, 数组, 通道数)。
    # 不改的话序号 0 被当成数组指针，ioreg 等一读属性就空指针 panic。改成调一次就跳出循环，与 13 的 AppleANXDPTX（0x69b3470）相同。
    "com.apple.driver.AppleSamsungDPTX": {
        0xfffffff00815ba00: (0xd2800017, 0x910052a2),      # mov x23,#0       → add x2,x21,#0x14
        0xfffffff00815ba04: (0x910062b5, 0xb9400fe3),      # add x21,x21,#0x18 → ldr w3,[sp,#0xc]
        0xfffffff00815ba08: (0xd10012a3, 0xd503201f),      # sub x3,x21,#4    → nop
        0xfffffff00815ba14: (0xaa1703e2, 0xd503201f),      # mov x2,x23       → nop
        0xfffffff00815ba30: (0x910006f7, 0x14000005),      # add x23,x23,#1   → b 0x815ba44
    },
    # 13 的 apple80211req 从 0x28 长到 0x30，长度编在 ioctl 命令号里：0x802869c8/0xc02869c9 → 0x803069c8/0xc03069c9。
    # 不改的话驱动一个请求都不认，全部返回 102，Wi-Fi 无 MAC、扫不到网。
    "com.apple.driver.AppleBCMWLANCoreLegacy": {
        0xfffffff007ff3e6c: (0x72b00508, 0x72b00608),
        0xfffffff007ff3e7c: (0x72b80508, 0x72b80608),
        0xfffffff007ff3ff8: (0x72b80508, 0x72b80608),
        0xfffffff007ff40b4: (0x72b00508, 0x72b00608),
        0xfffffff007ff40c4: (0x72b80508, 0x72b80608),
        0xfffffff007ff4120: (0x72b00508, 0x72b00608),
        0xfffffff007ff4130: (0x72b80508, 0x72b80608),
        0xfffffff007ff44bc: (0x72b0050a, 0x72b0060a),
        0xfffffff007ff4540: (0x72b0050b, 0x72b0060b),
        0xfffffff007ff458c: (0x72b0050b, 0x72b0060b),
        0xfffffff007ff4750: (0x72b00508, 0x72b00608),
        0xfffffff007ff4760: (0x72b80508, 0x72b80608),
        0xfffffff007ff5120: (0x72b00508, 0x72b00608),
        0xfffffff007ff5130: (0x72b80508, 0x72b80608),
    },
}


# 12 基类里有默认实现、13 改成纯虚（要驱动自己实现）的虚函数：补一份实现放进本 kext，填进该类虚表（派生类跟着继承）。
# {bundle: dict(words=指令字, calls={字下标: 12 里要 bl 的函数}, slots={类: {13 槽: 入口字下标}})}
GRAFTS = {
    # IODPController::handleGetDriveSettings / handleSetDriveSettings（12 槽 246/247 → 13 槽 248/249）：逐通道调控制器自己的
    # 单通道实现（12 槽 289/288，13 已删这两个槽，所以直接 bl）。13 的接口少了末尾的选项参数，单通道实现只存不读，传 0。
    # get(this, 归属, {u32 摆幅, u32 预加重}[], 通道数)；set(同上, u8[], u8[])。出错即返回错误码。
    "com.apple.driver.AppleSamsungDPTX": dict(
        words=[
            0xa9bc5ff8, 0xa90157f6, 0xa9024ff4, 0xa9037bfd, 0x9100c3fd, 0xaa0003f3, 0xaa0103f4, 0xaa0203f5, 0x2a0303f6, 0x52800017,
            0x52800000, 0x6b1602ff, 0x54000142, 0xaa1303e0, 0xaa1403e1, 0x2a1703e2, 0x8b374ea3, 0x91001064, 0x52800005, 0x94000000,
            0x110006f7, 0x34fffec0, 0xa9437bfd, 0xa9424ff4, 0xa94157f6, 0xa8c45ff8, 0xd65f03c0, 0xa9bb67fa, 0xa9015ff8, 0xa90257f6,
            0xa9034ff4, 0xa9047bfd, 0x910103fd, 0xaa0003f3, 0xaa0103f4, 0xaa0203f5, 0x2a0303f6, 0xaa0403f8, 0xaa0503f9, 0x52800017,
            0x52800000, 0x6b1602ff, 0x54000182, 0xaa1303e0, 0xaa1403e1, 0x2a1703e2, 0x8b374ea8, 0x29401103, 0x8b374305, 0x8b374326,
            0x52800007, 0x94000000, 0x110006f7, 0x34fffe80, 0xa9447bfd, 0xa9434ff4, 0xa94257f6, 0xa9415ff8, 0xa8c567fa, 0xd65f03c0,
        ],
        calls={19: 0xfffffff00815faec, 51: 0xfffffff00815fbf0},
        slots={"AppleSamsungDPTXController": {248: 0, 249: 27}}),
}


# 数据表里的虚成员函数指针（IOExternalMethod：object=0, 函数=虚表偏移, adj=1, 类型, 入参大小, 出参大小）：{12 表地址: (所属类, 项数)}。
# 偏移按该类的 12→13 槽映射改；同形而没登记的表构建直接报错。
METHOD_TABLES = {
    0xfffffff00717acf0: ("AGXDevice", 5),
}


# 搬来的只读/常量对象里要改的 8 字节：{12 地址: (原值, 新值)}
DATA_EDITS = {
    # AGXDevice 第 0 号方法（设备信息）的出参大小：12 是 0x38，13 的 AGXCompilerConnection 按 0x50 要（13 自带的 AGXG4P 也是 0x50，
    # 前 0x34 字节布局相同、其后 13 的函数同样不写）。声明成可变长度，12 版 AGXMetalA7 的 0x38 也能过。
    0xfffffff00717acf0 + 40: (0x38, 0xffffffff),
}


# 代码里写明了长度的对象：按"下一个被引用地址"定范围会取短
EXTENT = {
    0xfffffff00715be10: 0x1cc18,                               # AGXG3 的 GPU 固件：AGXFirmwareKextG3 0x86dd3b8 返回 (地址, 0x1cc18)
}


SETTLED = {0xfffffff000000000 | a: why for sites, why in (
    ((0x8749cdc, 0x8749d20, 0x8749d2c, 0x8749d70, 0x8749f78),
     "AGXAcceleratorG3_B0[0x1258] 是 AGXFirmware 对象内部 +0x3f0 处的指针（0x8749af0 存入），AGXFirmware 整类原样搬，布局不变"),
    ((0x804cec8, 0x804ced8, 0x804cef0, 0x804cf24, 0x804cf70),
     "AppleBCMWLANCore[0xa78] 是驱动自己分配的结构（0x7ff2148 存入），不是内核类"),
) for a in sites}


# 候选类映射不一致、按多数规则（+1）取的虚调用：AGXG3 里不是 +1 的只有 channel（槽 ≥26）、AGXEventMachine（槽 ≥55）、AGXMemoryMap（槽 27），
# 下面都已查明不是它们。按接收者出处（类, 偏移）或调用地址登记。
SETTLED_FIELDS = {
    ("AGXAccelerator", 0x2f0): "取出后按字符串键调槽 34；存进去的是 safeMetaCast 的结果（0x8733304），不是 channel；13 的 AGXG4P 同处 16 处都是 +1",
    ("AGXRenderTargetMemory", 0x100): "资源：调槽 28/29 时 channel 是参数", ("AGXRenderTargetMemory", 0x110): "同上",
    ("AGXParameterManagement", 0x40): "同上",
}


SETTLED_CALLS = {0xfffffff000000000 | a: why for sites, why in (
    ((0x877f8d4, 0x877f918, 0x877f958, 0x877f998, 0x877f9e0, 0x877fa28, 0x877fadc, 0x875e80c, 0x877cf6c), "OSDictionary::setObject(名字, 值)"),
    ((0x8742100,), "0x8761bf0 返回它用 OSDictionary::withCapacity 建的字典"),
    ((0x877d714, 0x877d74c), "new 0x88 = IOService 大小：槽 65 是 IORegistryEntry 的，槽 83 是 attach 之后的 IOService 方法"),
    ((0x80a8a88, 0x80a8b28, 0x80a8bc4, 0x80a8c58, 0x80a8ce4, 0x80a9234, 0x80a99cc), "IOCommandGate::commandSleep/commandWakeup（事件, [期限,] 0）"),
    ((0x80ad748, 0x80b54ac, 0x80b5694, 0x80b54d4, 0x80af008, 0x80b54fc, 0x80ae38c, 0x80ae3a8, 0x80ae3c8, 0x80ae3e4, 0x80ae308, 0x80ae344,
      0x80b11c8, 0x80b4fa8, 0x80bd264, 0x80b5190, 0x80b5218, 0x80b5238, 0x80b531c, 0x80b7b98, 0x80b7df8, 0x80b7e4c, 0x80bc390, 0x80bc678,
      0x80bc700, 0x80bd48c, 0x80bd4dc, 0x80bd818),
     "HSIC 自己不碰 USB 管道（都在 Shim 里）：命令门的 sleep/wakeup、字典 setObject、数组 getObject、总线包对象"),
    ((0x86ec080, 0x86ede60), "IOService::start / isOpen(0)"),
    ((0x7d56b58,), "看门狗命令表 0x87ce1d0 里的成员函数指针全是非虚函数（第二个字为 0）"),
    ((0x874caf8, 0x8757350, 0x8757378, 0x8757390, 0x8757428, 0x8757528, 0x874a020), "GART 表（加速器 +0x1708）里的 GART：存表的 0x874c4a0 刚读过它的 +0x2d0，channel 没这么大"),
    ((0x877f604, 0x877f640), "事件机：与 0x877ebf8 同一形式"),
    ((0x8749768,), "13 的 AGXG4P 同一处是 +1"),
    ((0x874dc90, 0x875f888, 0x8762f40), "带三个 0 参数；channel 的槽 30 没有参数"),
    ((0x87548d8, 0x8754908, 0x8754978, 0x8754994, 0x87549c8, 0x87549e0, 0x8754a4c, 0x8754a70, 0x8755164, 0x8755194, 0x8755240, 0x8755258,
      0x87552b0, 0x87552c8, 0x87555a0, 0x8755670, 0x87556a8, 0x87556f8, 0x8755be4, 0x8755c14, 0x8755cd0, 0x8755ce8, 0x87693e0, 0x8769470,
      0x8769608, 0x87696c0, 0x876982c, 0x876988c, 0x876991c, 0x8769e20, 0x8769e54, 0x8769e90, 0x8769fd8, 0x876a068, 0x876a290, 0x876a2e8,
      0x876a348),
     "资源（IOAccelResource2）：调槽 28/29 时 channel 是参数"),
    ((0x8758c14, 0x8758c98, 0x8759a74), "GART 页表的 IOBufferMemoryDescriptor：complete(0) 之后 release"),
    ((0x8224d94, 0x8227654, 0x82276a0), "13 的 AppleH7ADBE0 同一处是 +1（IOService）"),
    ((0x8712fac, 0x8714e60), "旧加速器家族，12 里没有 kext 派生它，不会执行"),
    ((0x87790b4,), "刚读过它的 +0x1f8，channel 没这么大"),
    ((0x874d484, 0x874dab4), "命令队列 / GL 上下文（IOAccelSubmitter2）取 pid，返回值随后交给 proc_name；加速器同槽返回常数 0x80"),
) for a in sites}


# kext 私有的非 OSObject 类，虚表原样搬、槽不移位。接收者不明的虚调用按 OSObject 规则 +1，若其实是这种对象就调错
# （上机：[AGXFirmware+0x160] 槽 24→25 越界取到 0）。槽数 >12 的私有类要查清它在哪里创建、流到哪些地方，并给这些地方定好类型，再登记。
SETTLED_PLAIN = {
    0xfffffff007592c38: "25 槽；只由加速器工厂虚槽 0x968 创建（唯一调用 0x8759dd4），存进 [AGXFirmware+0x160]",
    0xfffffff00758ee68: "16 槽；只内嵌在命令队列 +0x9a0、GL 上下文 +0x13a0，取地址后交给 3D channel 槽 31（0x8740084 参数 1）",
    0xfffffff0074f2ef8: "30 槽；唯一的全局对象 0x87eb8b0，只经 0x8218d48 取出（唯一调用 0x820ff00），存进显示对象 [+0x10f8]，再传给 0x822a3d4",
}


# 依赖链上的类里，下面这些不会作为"接收者不明"的对象出现（没有引用它的元类、没有直接调用过它的方法，也不经这些 kext 用到的接口传出来）。
# 比较候选类时跳过；依赖链里新冒出来、又没登记的分歧类会拦构建。
ABSENT = {
    "*": {"AppleM2ScalerCSCHalMSR", "AppleUSBHostDeviceUserClient", "AppleUSBHostInterfaceUserClient", "AppleUSBHostRequest", "AppleUSBHostRequestCompleter",
          "AppleUSBHostUserClient", "AppleUSBRequest", "CCFaultReport", "IO80211AWDLPeerManager", "IO80211ActionFrameDescriptor",
          "IO80211DriverCommandDescriptor", "IO80211Peer", "IO80211PeerManager", "IO80211ServiceRequestDescriptor", "IO80211VirtualInterface",
          "IODART", "IODARTMapper", "IODARTMapperNub", "IODARTVMAllocator", "IODARTVMAllocatorGeneric",
          "IODARTVMSpace", "IOSkywalkInterface", "IOSkywalkPacket", "IOSkywalkPacketBuffer", "IOSkywalkPacketBufferPool",
          "IOSkywalkPacketQueue", "IOSkywalkRxCompletionQueue", "IOSkywalkRxSubmissionQueue", "IOSkywalkTxCompletionQueue", "IOSkywalkTxSubmissionQueue",
          "IOSlowAdaptiveClockingDomain", "IosaColorManager", "IosaColorManagerMSR4", "IosaColorManagerMSR7", "RSNSupplicant",
          "Stopwatch"},
    "com.apple.driver.AppleBCMWLANCoreLegacy": {"AppleARMMIPIDSIController", "AppleOnboardSerialSkywalkInterface"},
    "com.apple.driver.AppleBCMWLANBusInterfaceHSICShim": {"AppleBCMWLANIO80211APSTAInterface", "AppleBCMWLANProximityInterface", "AppleSimpleUARTSync", "IOUSBHostStream"},
    "com.apple.driver.AppleBCMWLANBusInterfaceHSIC": {"AppleBCMWLANIO80211APSTAInterface", "AppleBCMWLANProximityInterface", "IOUSBHostStream"},
    "com.apple.AGXG3": {"IOAccelFIFOChannel2"},                  # channel 已由上面的"猜测"项逐处定论（子类 channel 都在本 kext 里）
    "com.apple.driver.AppleSamsungDPTX": {"IODPDevice", "AppleARMMIPIDSIController", "AppleARMPerformanceController", "IOAVIISAudioLinkDelegate", "IOAVService", "IOAVVideoInterface", "IODPService"},
    "com.apple.driver.AppleH6ADBE0": {"AppleARMMIPIDSIController"},
    "com.apple.driver.AppleMAX98711Amp": {"AppleARMDMAAudioDevice", "AppleARMPerformanceController"},
    "com.apple.driver.AppleS5L8960XSmartIO": {"AppleARMMIPIDSIController"},
    "com.apple.driver.AppleBasebandN51": {"AppleARMMIPIDSIController", "AppleOnboardSerialSkywalkInterface", "AppleSimpleUARTSync", "IOUSBHostIOSource", "IOUSBHostPipe"},
    "com.apple.driver.AppleD2089PMU": {"AppleSimpleUARTSync", "IOHIDEvent", "IOUSBDeviceController"},
}


ACCEPTED = {                                                    # 12 的外部函数地址 → 为什么没问题
    0xfffffff00811d870: "13 去掉了补默认参数的包装，参数由 family_build.CALL_ARGS 在调用点补",
    0xfffffff008729a14: "13 把父资源拆成单独函数，AGXG3 这里传的是 0",
    **dict.fromkeys((0xfffffff0081fa134, 0xfffffff0081fa1a4, 0xfffffff0081fa224), "RuntimeProperty 编号变了，enums.py 已换算"),
}

