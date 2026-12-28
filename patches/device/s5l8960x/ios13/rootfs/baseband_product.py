"""J72 基带（Mav7，radio 1）在 13.7 里缺的两处：硬件配置和 BBUpdater。

一、libCommCenterBase 的 GsmRadioPersonality。

13 的机型表仍认 J72（product 0x12、radio 1、vendor 2），按 product 回答的能力函数与 12.5.8 逐个模拟比对结果一致；固件目录
Mav7Mav8 和 kMav7Mav8QMIInterfaceMap 也都在。缺的只有 getHardwareConfiguration 的分支表：13 从 0x1b 起，0x12 落空就没有基带。
取 Air 2 蜂窝版（product 0x1e，13 的配置 0）这一档，再把 Mav10 与 Mav7 不同的开关改回 J72 在 12.5.8 里的值。
12 → 13 的字段对应关系，由两代共有的 30 个配置各自跑一遍构造函数、按每个字段在所有配置下的取值对齐得到。
本机只会走到配置 0，所以直接改这条分支上的写入指令。

二、libBBUpdaterDynamic 的各个工厂函数不再认 radio 1，CommCenter 报 BBUpdater error 4，每两秒重启一次基带。
控制器里按 radio 取的常量 13 仍带着 radio 1 的值，与 12.5.8 相同；缺的是工厂里的分支和三段 EUR4 代码：
  通信、熔丝、个性化参数、供应   12 里 1 与 2/6 或 2,3,4,6,8 同类，只补掩码
  编程器   BBUEUR4Programmer 的构造函数和虚表都还在，改调它
  加载器   直接用基类 BBUEURLoader（12 的 EUR4 只多一个取个性化参数的虚函数，基类那个入口跳到补上的实现）
  初始化器 12 里与 2 的类差 3 个虚函数，13 的控制器只调到其中的复位；对象用 2 的类，复位换成 EUR4 的
  上电     12 对 vendor 2 / radio 1 用旧的 BBUpdaterPersonalized，第一步 prepare(2, 复位=0)：沿用内核已经上好电的模块。
           13 删了这个类，都走新状态机，固定 prepare(2, 复位=1) 先断电重启。阶段 2 改成总走不复位的分支，与 12 相同
           （出错后的复位由 CommCenter 自己发，重试时的断电是另一个虚函数，都不受影响）
  启动完成 12 推完固件还要等模块起来（约 27 秒）才返回；13 的普通开机推完就返回，CommCenter 立刻去连，
           模块没就绪就写超时、反复复位。0xf64c 里的启动调用换成补上的 boot，等到就绪再返回
补的代码在 baseband_eur4.S，放在 J72 走不到的函数里。只有 J72 用这份缓存，被占的 radio 2 分支没有别人走。
"""
import struct
import tempfile
from pathlib import Path

from core.assembly import assemble
from patches.lib.epitaxy import isa

LIBRARY = "/System/Library/Frameworks/CoreTelephony.framework/Support/libCommCenterBase.dylib"
EDITS = (       # (库内偏移, 原指令, 新指令)
    (0x3e024, 0x97fc32a6, 0x528003c0),      # bl _TelephonyRadiosGetProduct → mov w0, #0x1e
    (0x3f018, 0x39069a68, 0x39069a7f),      # +0x1a6（12 的 +0x1be）= 0
    (0x3f01c, 0x3906a268, 0x3906a27f),      # +0x1a8（12 的 +0x1c1）= 0
    (0x3fbe0, 0x39062a69, 0x39062a7f),      # +0x18a（12 的 +0x1a2）= 0
    (0x3fbe8, 0x39062669, 0x3906267f),      # +0x189（12 的 +0x1a1）= 0
    (0x3fbec, 0xb9019669, 0xb901967f),      # +0x194（12 的 +0x1ac）= 0
    (0x3fbf0, 0xb901a269, 0xb901a27f),      # +0x1a0（12 的 +0x1b8）= 0
    (0x3fbf8, 0xfd000340, 0xf900035f),      # +0x18c / +0x190（12 的 +0x1a4 / +0x1a8）= 0
    (0x3fbfc, 0x3906c669, 0x3906c67f),      # +0x1b1（12 的 +0x1d0）= 0
    (0x3fc00, 0x3903d669, 0x3903d67f),      # +0xf5（12 的 +0xf5）= 0
)

UPDATER = "/usr/lib/libBBUpdaterDynamic.dylib"
UPDATER_EDITS = (
    (0x44a64, 0x52800889, 0x528008c9),      # 通信：mov w9, #0x44 → #0x46
    (0x651a4, 0x52800889, 0x528008c9),      # 初始化器：同上
    (0x58b60, 0x360001d6, 0x1400000e),      # 阶段 2 的上电：tbz w22, #0, 0x58b98 → b 0x58b98（不先断电）
    (0x69394, 0x52802b89, 0x52802bc9),      # 熔丝：mov w9, #0x15c → #0x15e
    (0x697f8, 0x52802b89, 0x52802bc9),      # 供应
    (0x72290, 0x52802b89, 0x52802bc9),      # 个性化参数
    (0x91a64, 0x52802b89, 0x52802bc9),      # 编程器
    (0x91a88, 0x97ff82c5, 0x97ff3d72),      # bl BBUEUR2Programmer → bl BBUEUR4Programmer
    (0x91a8c, 0x52821a88, 0x14000038),      # 不再换成 Mav10 的虚表：b 0x91b6c
    (0x91c1c, 0x52802b89, 0x52802bc9),      # 编程器进度权重（函数体换成 EUR4 的，见 HOST）
    (0x9fb7c, 0x52800889, 0x528008c9),      # 加载器
    (0x9fb98, 0x97ff1e3b, 0x97fd8c97),      # bl BBUEUR10Loader → bl BBUEURLoader
    (0x9fc38, 0x51000808, 0x51000408),      # 加载器进度权重：sub w8, w0, #2 → #1
)
HOST, HOST_SIZE = 0x7f918, 0xf48            # radio 2,3,4,6,8 的编程器进度权重
HOOKS = (                                   # (库内偏移, 原指令, 跳到 baseband_eur4.S 的哪个函数)
    (0x03dd0, 0xd10703ff, "query"),         # BBUEURLoader 取个性化参数
    (0x6e70c, 0xa9ba6ffc, "reset"),         # Mav10 初始化器的复位
)
BOOT_CALL = 0xf698, 0x97fff979              # 普通开机里的 bl 启动 → bl boot
DLOAD = "/usr/lib/libETLDLOADDynamic.dylib"
IMPORTS = {"CREATE_CHIP_ID": b"_ETLDLOADCommandCreateChipIDRequest", "PARSE_CHIP_ID": b"_ETLDLOADCommandParseChipIDResponse",
           "CREATE_PK_HASH": b"_ETLDLOADCommandCreatePkHashRequest", "PARSE_PK_HASH": b"_ETLDLOADCommandParsePkHashResponse"}


def _words(base, edits):
    return [(base + offset, struct.pack("<I", old), struct.pack("<I", new)) for offset, old, new in edits]


def _updater_edits(cache):
    base, exports = cache.images[UPDATER].address, cache.images[DLOAD].exports
    defines = {"HOST": hex(HOST), **{key: hex(exports[name] - base) for key, name in IMPORTS.items()}}
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(Path(__file__).with_name("baseband_eur4.S"), Path(work) / "eur4.o", defines)
    if len(code) > HOST_SIZE:
        raise ValueError("baseband_eur4.S 超出可用空间")
    hooks = [(offset, old, isa.b(offset, HOST + symbols[name])) for offset, old, name in HOOKS]
    hooks.append((*BOOT_CALL, isa.bl(BOOT_CALL[0], HOST + symbols["boot"])))
    return [*_words(base, (*UPDATER_EDITS, *hooks)), (base + HOST, cache.read(base + HOST, len(code)), bytes(code))]


def cache_edits(cache):
    return _words(cache.images[LIBRARY].address, EDITS) + _updater_edits(cache)
