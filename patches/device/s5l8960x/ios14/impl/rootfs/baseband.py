"""J72 基带（Mav7，radio 1）在 14.8 里缺的地方。做法照 13（ios13/impl/rootfs/baseband_product.py，已上机），这里说 14 不同的。

一、libCommCenterBase 的 GsmRadioPersonality：机型表同样缺 0x12，同样借 0x1e 再改回十个字段，只是字段后移了 8～16 字节。

二、libBBUpdaterDynamic：
  按 radio 分支的工厂   13 只补掩码；14 把 radio 1 从所有分支里删了，直接把取 radio 的那次调用改成 2（radio）
  BBUCapabilities       各阶段的重试次数、超时都按里面的 radio 取，14 对 1 一律给 0。里面也记成 2；13 对 1 和 2 取值不同的几处
                        再单独改回 1 的值（edits）
  初始化器              14 又带回了 BBUEUR4Initializer，直接用它，不用再补复位
  固件清单              BBUEUR4UpdateSource 整个删了。借 Mav10 清单类的对象，换掉它读文件、列条目、查齐全、算摘要这四个函数
                        （baseband_eur4.S 的 populate / items / complete / hashes），其余虚函数是各机型共用的
  固件版本              Mav10 的解析类只差文件名前缀，把前缀改成 Mav7Mav8
  取个性化参数、普通开机等模块就绪、上电不断电   同 13

三、libBasebandManager、ABMHelper、libETLDynamic、libABMCommandDriversEUR：13 里 1 和 2 走同一分支（HSIC、QMI 通道映射、
崩溃转储、软复位、发射功率等），14 只剩 2。同样把取 radio 的调用改成 2；Capabilities 的几个判断直接读对象里的 radio，也按 2 算。

四、libETLDLOADDynamic：Mav7 的下载协议是旧版，取序列号的请求只有一个命令字；13 按 radio 区分，14 只剩新格式。

逐处对照的办法：13、14 里每个取 radio 的地方各按 1 和 2 模拟一遍，13 走同一分支而 14 不同的才改。
只有 J72 用这份缓存，被占的 Mav10 分支没有别人走。
"""
import struct
import tempfile
from pathlib import Path
from typing import NamedTuple

from core.assembly import assemble
from patches.lib.epitaxy import isa

SOURCE = Path(__file__).with_name("baseband_eur4.S")
PERSONALITY = "libCommCenterBase.dylib"
UPDATER = "libBBUpdaterDynamic.dylib"
DLOAD = "libETLDLOADDynamic.dylib"
IMPORTS = {"CREATE_CHIP_ID": b"_ETLDLOADCommandCreateChipIDRequest", "PARSE_CHIP_ID": b"_ETLDLOADCommandParseChipIDResponse",
           "CREATE_PK_HASH": b"_ETLDLOADCommandCreatePkHashRequest", "PARSE_PK_HASH": b"_ETLDLOADCommandParsePkHashResponse"}
RADIO_2 = 0x52800040                        # bl _TelephonyRadiosGetRadio → mov w0, #2
FIELD, FIELD_2 = 0xb9400408, 0x52800048     # ldr w8, [x0, #4] → mov w8, #2
FIRMWARE_PREFIX = b"Mav7Mav8\0"


class Release(NamedTuple):
    """偏移都是库内的。addresses 传给 baseband_eur4.S，HOST 是放代码的函数。"""
    addresses: dict
    host_size: int
    hooks: tuple            # (偏移, 原指令, 跳到 baseband_eur4.S 的哪个函数)
    boot_call: tuple        # 普通开机里的 bl 启动 → bl boot
    prefix: int             # BBUEUR10FirmwareVersion::kFirmwarePrefix（字符串指针）
    personality: tuple      # (偏移, 原指令, 新指令)
    radio: dict             # 库 → (偏移, 原指令)
    capabilities: dict      # 库 → Capabilities 里读 radio 的偏移
    edits: dict             # 库 → (偏移, 原指令, 新指令)


IOS14 = Release(
    addresses={
        "HOST": 0x80a24, "OPERATOR_NEW": 0xbec8c, "STACK_CHK_FAIL": -0x13e3ba0, "STACK_GUARD_SLOT": 0x31cab0b8,
        "CF_ALLOCATOR_SLOT": 0x31cab0e0, "CF_DATA_CREATE": -0x8bd6a0, "FRAME_FREE": 0xbdf3c, "CREATE_SERIAL": 0xbdb70,
        "PARSE_SERIAL": 0xbdbac, "RECEIVE": 0xbdbc4, "SEND": 0xbdbd0, "NEW_SERIAL": 0x8ed10, "NEW_CHIP_ID": 0x8f0d4,
        "PK_HASH_VTABLE": 0x31cb2120, "SET_WEIGHT": 0x48490, "BOOTUP": 0xe500, "PREPARE_STAGE": 0x17134,
        "PING_BOOTED": 0xe864, "FILE_EXISTS": 0x6cdfc, "FILE_READ": 0x6cfe8, "MBN_IMAGE": 0x9030c,
        "ELF_PARSER": 0x96c2c, "DSP_IMAGE": 0xb48b8, "EUR4_ITEM": 0x60a00, "SBL_VTABLE": 0x31cb0630,
        "APPS_VTABLE": 0x31cb11f0, "HASH_VTABLE": 0x31cae418,
    },
    host_size=0xdfc,
    hooks=(
        (0x049ac, 0xd10703ff, "query"),
        (0x796f4, 0xd106c3ff, "populate"),
        (0x7df18, 0xd10103ff, "items"),
        (0x7ea5c, 0xd10103ff, "complete"),
        (0x7ec18, 0xd106c3ff, "hashes"),
    ),
    boot_call=(0x10018, 0x97fff93a),
    prefix=0x2a1ae9d0,
    personality=(
        (0x47b6c, 0x9401007d, 0x528003c0),
        (0x485b0, 0x3906da68, 0x3906da7f),
        (0x485b4, 0x3906e268, 0x3906e27f),
        (0x492b0, 0x39066a69, 0x39066a7f),
        (0x492b8, 0x39066669, 0x3906667f),
        (0x492bc, 0xb901a669, 0xb901a67f),
        (0x492c0, 0xb901b269, 0xb901b27f),
        (0x492c8, 0xfd000340, 0xf900035f),
        (0x492cc, 0x39070269, 0x3907027f),
        (0x492d0, 0x3903f669, 0x3903f67f),
    ),
    radio={
        "libBBUpdaterDynamic.dylib": (
            (0xb094c, 0x9630a28f), (0x48d9c, 0x9632417b), (0x64afc, 0x9631d223), (0x6b744, 0x9631b711),
            (0x6bbf4, 0x9631b5e5), (0x741a8, 0x96319478), (0x8fd6c, 0x96312587), (0x8ffa4, 0x963124f9),
            (0x9da40, 0x9630ee52), (0x9dbd4, 0x9630eded), (0xa7888, 0x9630c6c0), (0xa7a54, 0x9630c64d),
            (0x71a1c, 0x96319e5b), (0xb975c, 0x96307f0b),
        ),
        "libETLDynamic.dylib": (
            (0x056b8, 0x97d25c66), (0x06788, 0x97d25832), (0x17f0c, 0x97d21251), (0x183e8, 0x97d2111a),
            (0x19dbc, 0x97d20aa5), (0x19f20, 0x97d20a4c), (0x1c6fc, 0x97d20055), (0x1d030, 0x97d1fe08),
            (0x1d078, 0x97d1fdf6), (0x1d120, 0x97d1fdcc),
        ),
        "libABMCommandDriversEUR.dylib": (
            (0xba488, 0x940078f2),
        ),
        "libBasebandManager.dylib": (
            (0x118f0, 0x97b786a6), (0x11a00, 0x97b78662), (0x13454, 0x97b77fcd), (0x75680, 0x97b5f742),
            (0x756ac, 0x97b5f737), (0xa6550, 0x97b5338e), (0xaf904, 0x97b50ea1), (0xbdfc0, 0x97b4d4f2),
            (0x1040e8, 0x97b3bca8), (0x1049ec, 0x97b3ba67), (0x104a08, 0x97b3ba60), (0x1520fc, 0x97b284a3),
        ),
        "ABMHelper": (
            (0x3b288, 0x96c4b6b9), (0x3b384, 0x96c4b67a), (0x3b3cc, 0x96c4b668), (0x3be80, 0x96c4b3bb),
            (0x3beac, 0x96c4b3b0), (0x8b740, 0x96c3758b), (0xdaa24, 0x96c238d2), (0xdaaac, 0x96c238b0),
            (0xdcc08, 0x96c23059), (0x112238, 0x96c15acd), (0x11c930, 0x96c1310f), (0x11ca3c, 0x96c130cc),
            (0x11e50c, 0x96c12a18),
        ),
    },
    capabilities={
        "libBasebandManager.dylib": (0xa5fac, 0xa612c, 0xa6140, 0xa61c8, 0xa66bc),
        "ABMHelper": (0x8b19c, 0x8b31c, 0x8b330, 0x8b3b8, 0x8b8ac),
    },
    edits={
        "libBBUpdaterDynamic.dylib": (
            (0x64bc0, 0x9018e268, 0xf018e248),      # 初始化器：虚表换成 BBUEUR4Initializer
            (0x64bc4, 0x9128a108, 0x913e2108),
            (0x59214, 0x360001d6, 0x1400000e),      # 阶段 2 的上电：不先断电
            (0x60c00, 0x52800016, 0x529d4c16),      # 每个镜像之间等模块重新握手：60 秒（12 的 EFSEraseWaitTime，14 对 Mav7 折成了 0）
            (0x8fdac, 0x97ff91c5, 0x97ff430b),      # 编程器：BBUEUR4Programmer 的构造函数
            (0x8fdb0, 0x52821988, 0x1400004f),      # 不再换成 Mav10 的虚表
            (0x9dae4, 0x97ff3111, 0x97fd97d6),      # 加载器：基类 BBUEURLoader
            (0x60aa4, 0x912f2108, 0x912ec108),      # 条目：rpm 按 SBL 镜像认（BBUEURRPMImage 的虚表删了）
            (0xb9794, 0xd018dfa8, 0x9018dfc8),      # 加载器版本：BBUEURLoaderVersion
            (0xb9798, 0x9132a108, 0x91304108),
            (0xb97a8, 0x97fea2bb, 0x97ff493c),      #   它的解析函数
            (0x09a64, 0x54000261, 0x14000013),      # 查询信息前总是复位
            (0x71f3c, 0x540000a1, 0x14000005),      # 序列号带芯片 ID 前缀
            (0xa60a8, 0xb9400508, 0x52800028),      # 没有崩溃转储 GPIO
            (0x168b4, 0xb9400516, 0x52800036),      # 没有基带文件系统分区
            (0x067d8, 0x531f7908, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 1
            (0xa4794, 0x531f7908, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 1
            (0x03a9c, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
            (0x06728, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
            (0x09fac, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
            (0x0a0c8, 0x1a883128, 0xd503201f),      # 控制器里按 radio 取的一个常量，13 对 Mav7 取 4
            (0x7d718, 0xd106c3ff, 0x17ff7ec9),      # 固件清单：两个只对 Mav10 有意义的虚函数退回基类
            (0x7f328, 0xd101c3ff, 0x17ffb8db),
        ),
        "libETLDLOADDynamic.dylib": (
            (0x00bc8, 0x340000c0, 0x14000007),      # 取序列号的请求只发命令字（新版多一个 0xdd，Mav7 不认）
            (0x018dc, 0x540000c8, 0x14000006),      # 协议版本 0
            (0x018f4, 0x52800040, 0x52800000),      #   同上
        ),
        "libETLDynamic.dylib": (
            (0x26f24, 0x52800600, 0x52800280),      # 清单摘要长度 0x30 → 0x14（SHA-1）
            (0x26f8c, 0x52800614, 0x52800294),      #   同上
        ),
    },
)


def _base(cache, library):
    return next(image.address for path, image in cache.images.items() if path.endswith("/" + library))


def _host(cache, release):
    """拼出放进 HOST 的代码，返回 (代码, 符号)；固件前缀字符串接在末尾。"""
    base = _base(cache, UPDATER)
    exports = next(image.exports for path, image in cache.images.items() if path.endswith("/" + DLOAD))
    defines = {name: f"({value:#x})" for name, value in release.addresses.items()}
    defines.update({name: f"({exports[symbol] - base:#x})" for name, symbol in IMPORTS.items()})
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(SOURCE, Path(work) / "eur4.o", defines)
    symbols = {**symbols, "prefix": len(code)}
    code = bytes(code) + FIRMWARE_PREFIX
    if len(code) > release.host_size:
        raise ValueError("baseband_eur4.S 超出可用空间")
    return code, symbols


def cache_edits(cache, release):
    host = release.addresses["HOST"]
    code, symbols = _host(cache, release)
    words = {PERSONALITY: list(release.personality), UPDATER: []}
    for library, items in release.radio.items():
        words.setdefault(library, []).extend((offset, old, RADIO_2) for offset, old in items)
    for library, offsets in release.capabilities.items():
        words.setdefault(library, []).extend((offset, FIELD, FIELD_2) for offset in offsets)
    for library, items in release.edits.items():
        words.setdefault(library, []).extend(items)
    words[UPDATER] += [(offset, old, isa.b(offset, host + symbols[name])) for offset, old, name in release.hooks]
    offset, old = release.boot_call
    words[UPDATER].append((offset, old, isa.bl(offset, host + symbols["boot"])))

    edits = []
    for library, items in words.items():
        base = _base(cache, library)
        edits += [(base + offset, struct.pack("<I", old), struct.pack("<I", new)) for offset, old, new in items]
    base = _base(cache, UPDATER)
    edits.append((base + host, cache.read(base + host, len(code)), code))
    pointer = cache.read(base + release.prefix, 8)          # 高 3 字节是重定位链，低 5 字节是地址
    edits.append((base + release.prefix, pointer, (base + host + symbols["prefix"]).to_bytes(5, "little") + pointer[5:]))
    return edits
