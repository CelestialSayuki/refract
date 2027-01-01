"""N56、N61 原机 12.5.8 驱动 → iOS 13～15（J96 内核）、16（tvOS 16.6 J42d 内核）的移植配置（REFRACT_PORT），引擎在 patches/lib/epitaxy/classes，各表用法见 port.EMPTY。

两台的 12.5.8 是同一份内核（kernelcache.release.iphone7），地址通用。环境变量 REFRACT_NATIVE 选机型和版本，如 n56-14；后面再跟驱动名就只搬那一个，如 n56-15-AppleCS42L67Audio。由 native_build.py 调用。
16 的 PMU 用 tvOS 内核自带的，音频跟着 15.8.8 的音频栈一起搬（ios16/kc/carry.py，施主就是单搬音频的 15）。
"""
import os

from core import firmware
from patches.shared.kc.carry import versions
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy.classes import matching, steps


BOARD, _version, *_only = os.environ.get("REFRACT_NATIVE", "n56-13").split("-")
VERSION = int(_version)
NAME = "-".join((BOARD, f"ios{VERSION}", *_only))
K12_PATH = firmware.get(f"{BOARD}-16H88/kernel.raw")
K13_PATH = firmware.get({13: "j96-17H35", 14: "j96-18H17", 15: "j96-19H422", 16: "j42d-20M73"}[VERSION] + "/kernel.raw")
CTOR12, PURE12 = 0xfffffff007cb0d60, 0xfffffff007cdb6c0
CTOR13 = {13: 0xfffffff0075b846c, 14: (0xfffffff007636bb0, 0xfffffff0076373ec), 15: (0xfffffff007687bb8, 0xfffffff0076882d4),
          16: (0xfffffff0076a2d88, 0xfffffff0076a3748)}[VERSION]
IOSERVICE_N12, SLOT_SHIFT, DEEP_NEW = 167, 1, VERSION > 13
PERSONALITIES, STRICT_FIELDS = False, True
VIBRATOR, CHARGER, CODEC, PMU, WATCHDOG = (f"com.apple.driver.{name}" for name in (
    "AppleDRV2604Vibrator", "AppleSN2400Charger", "AppleCS42L67Audio", "AppleD2186PMU", "AppleARMWatchDogTimer"))
ORDER = [PMU, VIBRATOR, CHARGER, "com.apple.driver.ApplePinotLCD", "com.apple.driver.AppleChestnutDisplayPMU"]
if VERSION == 16:
    ORDER.remove(PMU)
elif BOARD == "n56" or VERSION == 15:                           # N61 的 13、14 还没做音频
    ORDER.append(CODEC)
if _only:
    ORDER = [f"com.apple.driver.{name}" for name in _only]

if PMU in ORDER:
    # 看门狗的基类 AppleARMWatchDogTimer 新内核里没有：把它在 12 的 AppleARMPlatform 里那一段当成单独的 kext 一起搬（J72 的 PMU 同样做法）
    VIRTUAL = {WATCHDOG: dict(parent="com.apple.driver.AppleARMPlatform", lo=0xfffffff007e7f198, hi=0xfffffff007e805d0)}
matching.ahead(K12_PATH=K12_PATH, K13_PATH=K13_PATH, VIRTUAL=globals().get("VIRTUAL", {}))        # 等差异表的工夫先把函数配起来
_table = versions.table("iphone7", K12_PATH, VERSION)
LATER = ("STEPS",), lambda: dict(STEPS=steps.load(_table()))

if CODEC in ORDER:
    # 接收者推不出的虚调用；类和槽号对照 13 自带 AppleCS42L81Audio 的同一函数、或实机验证过的旧产物
    SITE_SEEDS = {0xfffffff000000000 | a: c for a, c in {
        0x86f0b9c: "AppleARMIISDevice", 0x86f9598: "AppleARMIISDevice",
        0x86f010c: "AppleCS42L67MikeyBus", 0x86f0260: "AppleCS42L67MikeyBus",
        0x86f20fc: "AppleCS42L67MikeyBus", 0x86f2128: "AppleCS42L67MikeyBus",
        0x86f27d8: "AppleCS42L67Mikey", 0x86f2abc: "AppleCS42L67Mikey", 0x86f2d2c: "AppleCS42L67Mikey",
        0x86f7b44: "AppleCSCodecMikeyBusAudio",
        0x86f7f4c: "AppleCSCodecMikeyBus",
        0x86f826c: "IOMikeyBusDockPort",
        0x86f87fc: "IOService",
    }.items()}
    # 只被直接调用的小函数，参数是耳机总线的音频设备（读父类的 +0x140，13 是 +0x148）
    RECEIVER_SEEDS = {CODEC: {0xfffffff0086f9590: {0: "AppleCSCodecMikeyBusAudio"}}}
    # 均衡器控件的编号：12 是 437，13 是 439，14、15 是 441（movz w1/w2 三处、cmp w1 三处）
    _EQ = 439 if VERSION == 13 else 441
    WORDS = {0xfffffff000000000 | a: (word | 437 << shift, word | _EQ << shift) for a, word, shift in (
        (0x86f0708, 0x52800001, 5), (0x86f0748, 0x52800001, 5), (0x86f2e34, 0x52800002, 5),
        (0x86f3080, 0x7100003f, 10), (0x86f3098, 0x7100003f, 10), (0x86f4590, 0x7100003f, 10))}
# 充电驱动里推不出的虚调用都是 +1，和 iPhone 6s Plus 自带的那份一致；接收者是 I2C 设备，不会是这些。音频那几处是登记属性，不会是 HID 元素
ABSENT = {"*": set(),
          CHARGER: {"AppleARMPMUAccessoryPS", "AppleARMCHRPNVRAM", "AppleARMIO", "AppleARMNORFlashController", "AppleARMNORFlashDevice", "AppleARMSPMIDevice"},
          CODEC: {"IOHIDElementPrivate", "AppleARMCFIFlashController", "AppleARMCHRPNVRAM", "AppleARMIO", "AppleARMMIPIDSIController", "AppleARMNORFlashController", "AppleARMSPIFlashController", "AppleARMSPMIDevice"}}
if VERSION == 16:
    ABSENT[CHARGER] |= {"ApplePMGRTempSensor", "AppleUSBRequest", "IOAccessoryManager", "IOAccessoryPowerSource", "IODTNVRAM", "IOHIDElementPrivate",
                        "IOHIDEvent", "IOSkywalkInterface", "IOSkywalkPacketBufferPool", "IOSkywalkPacketQueue", "IOSlowAdaptiveClockingDomain",
                        "IOUserIterator", "OSKext"}
if PMU in ORDER:
    FAMILIES = {PMU: dict(members=[WATCHDOG, PMU], rename_classes=[], rename_bundles={}, depends={PMU: [WATCHDOG]}, suffix="A8")}
    FACTS = {"AppleARMRTC": [(0xdc, 0xe4, 4)]}                # 和 J72 的 D2089 同一个函数对照
    # kern.monotonicclock* 的 sysctl 处理函数：arg1 是注册时的 this
    RECEIVER_SEEDS = {**globals().get("RECEIVER_SEEDS", {}), PMU: {0xfffffff007ffcea0: {1: "AppleD2186PMURTC"}, 0xfffffff007ffcee4: {1: "AppleD2186PMURTC"},
                                                                  0xfffffff007ffcfbc: {1: "AppleD2186PMURTC"}}}
    SETTLED_CALLS = {0xfffffff007e7fb98: "看门狗命令表 0x895fda0 里的成员函数指针全是非虚函数（第二个字为 0）"}
    LOAD_SEEDS = {0xfffffff007ffc16c: "AppleD2186PMU"}   # ADC 的中断回调：[this+0x40]，前面 0x7ffc144 同一个字段
    ABSENT[PMU] = {"AppleARMIO", "AppleARMSPMIDevice", "AppleARMPMUAccessoryPS"}
# 按名字在新内核里取：15 起有带类型的分配函数，长得像、参数不同，按内容会配错；看门狗和 sysctl 用到的内核函数太小，按内容认不出
SYMBOLS = {0xfffffff000000000 | a: name for a, name in {
    0x7cb4b54: "__ZN8OSObjectnwEm", 0x7cb4a64: "__ZN8OSObjectdlEPvm", 0x7cdbf10: "__Znwm", 0x7cdbf84: "__ZdlPv",
    0x76bbad0: "_Debugger", 0x76bbe78: "_kdp_register_callout", 0x76db40c: "_processor_info", 0x76db678: "_processor_start", 0x76dbc58: "_processor_exit",
    0x76df500: "_assert_wait", 0x76dfc94: "_assert_wait_deadline", 0x76e4290: "_thread_block", 0x7715108: "_thread_policy_set", 0x7823bac: "_cpu_broadcast_xcall", 0x7824160: "_cpu_xcall",
    0x7824628: "_cpu_to_processor", 0x78247e4: "_cpu_number", 0x7baa12c: "_sysctl_handle_quad", 0x7baa2ac: "_sysctl_handle_string",
    0x7cb00f0: "_OSTestAndSet", 0x7cb014c: "_OSTestAndClear", 0x7d9854c: "_strtol", 0x7dc15bc: "_PE_reboot_on_panic",
    0x7d9dcdc: "__ZN15IOWatchDogTimerC2EPK11OSMetaClass", 0x7d9dcf8: "__ZN15IOWatchDogTimerD2Ev",
    0x8a58ab0: "_sysctl__kern_children", 0x8a58ad0: "_sysctl__debug_children"}.items()}
_names = Kernel(K13_PATH).symbols()
MANUAL = {a: _names[name] for a, name in SYMBOLS.items() if name in _names}
# AppleARMPMU 里父类 AppleARMFunctionCharger 的五个小函数，各版代码逐条相同（14、15 另和 6s Plus 充电驱动的外部引用对过）
MANUAL |= {0xfffffff007f50000 | a: 0xfffffff000000000 | b for a, b in zip((0x3f4, 0x41c, 0x44c, 0x468, 0x484), {
    13: (0x650a3c4, 0x650a3ec, 0x650a434, 0x650a450, 0x650a46c), 14: (0x5fb43e4, 0x5fb440c, 0x5fb4454, 0x5fb4470, 0x5fb448c),
    15: (0x5e104a4, 0x5e104c8, 0x5e10510, 0x5e1052c, 0x5e10548), 16: (0x5fa14cc, 0x5fa14f0, 0x5fa1538, 0x5fa1554, 0x5fa1570)}[VERSION])}
if VERSION == 13:
    MANUAL[0xfffffff007ff33b0] = 0xfffffff006d992dc           # AppleDialogPMU 的析构：虚表第 0 项前一条
if VERSION == 15:
    KEPT_IN = {"AppleARMIISDevice": "com.apple.driver.AppleIISController"}           # 这个类换了 kext
    MANUAL |= {0xfffffff007e6f5e0: 0xfffffff005c8510c,        # 它的工厂函数（15 自带音频驱动引用的同一个）
               0xfffffff007e7b300: 0xfffffff005b22978}        # 年月日时分秒 → 秒数
