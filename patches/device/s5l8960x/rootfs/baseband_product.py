"""CommCenter 和 BBUpdater 认 A7 的蜂窝基带（Mav7，radio 1）：都是共享缓存里的改动，各系统缺什么见 <系统>/rootfs/baseband_product。

13 只补掩码和几段代码；14 起把 radio 1 整个删了，改法相同（Release、cache_edits、baseband_eur4.S），只是地址不同。
"""
import struct
import tempfile
from pathlib import Path
from typing import NamedTuple

from core.assembly import assemble
from core.overlay import SourceOverlay
from patches.lib.epitaxy import isa

SOURCE = Path(__file__).with_name("baseband_eur4.S")
PERSONALITY = "libCommCenterBase.dylib"
UPDATER = "libBBUpdaterDynamic.dylib"
DLOAD = "libETLDLOADDynamic.dylib"
IMPORTS = {"CREATE_CHIP_ID": b"_ETLDLOADCommandCreateChipIDRequest", "PARSE_CHIP_ID": b"_ETLDLOADCommandParseChipIDResponse",
           "CREATE_PK_HASH": b"_ETLDLOADCommandCreatePkHashRequest", "PARSE_PK_HASH": b"_ETLDLOADCommandParsePkHashResponse"}
RADIO_2 = 0x52800040                        # bl _TelephonyRadiosGetRadio → mov w0, #2
FIELD, FIELD_2 = 0xb9400408, 0x52800048     # ldr w8, [x0, #4] → mov w8, #2
RET = 0xd65f03c0
FIRMWARE_PREFIX = b"Mav7Mav8\0"


class Release(NamedTuple):
    """偏移都是库内的。addresses 传给 baseband_eur4.S，HOST 是放代码的函数。"""
    addresses: dict
    host_size: int
    hooks: tuple            # (偏移, 原指令, 跳到 baseband_eur4.S 的哪个函数)
    boot_call: tuple        # 普通开机里的 bl 启动 → bl boot
    prefix: int             # BBUEUR10FirmwareVersion::kFirmwarePrefix（字符串指针）
    personality: tuple      # (偏移, 原指令, 新指令)
    edits: dict             # 库 → (偏移, 原指令, 新指令)
    radio: dict = {}        # 库 → (偏移, 原指令)
    capabilities: dict = {} # 库 → Capabilities 里读 radio 的偏移
    values: dict = {}       # 库 → {导出的能力函数: 固定的返回值（数或字符串）}


def _base(cache, library):
    return next(image.address for path, image in cache.images.items() if path.endswith("/" + library))


def _host(cache, release, imports=None):
    """拼出放进 HOST 的代码，返回 (代码, 符号)；固件前缀字符串接在末尾。imports：IMPORTS 各函数的库内偏移，不给就按缓存里的算。"""
    if imports is None:
        base = _base(cache, UPDATER)
        exports = next(image.exports for path, image in cache.images.items() if path.endswith("/" + DLOAD))
        imports = {name: exports[symbol] - base for name, symbol in IMPORTS.items()}
    defines = {name: f"({value:#x})" for name, value in {**release.addresses, **imports}.items()}
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(SOURCE, Path(work) / "eur4.o", defines)
    symbols = {**symbols, "prefix": len(code)}
    code = bytes(code) + FIRMWARE_PREFIX
    if len(code) > release.host_size:
        raise ValueError("baseband_eur4.S 超出可用空间")
    return code, symbols


def _constant(value):
    """整个函数换成返回固定值；字符串接在 ret 后面。"""
    if isinstance(value, bytes):
        return struct.pack("<2I", 0x10000040, RET) + value + b"\0"                # adr x0, #8
    words = [0x52800000 | (value & 0xffff) << 5]                                  # mov w0, #低 16 位
    if value >> 16:
        words.append(0x72a00000 | (value >> 16) << 5)                             # movk w0, #高 16 位, lsl #16
    return struct.pack(f"<{len(words) + 1}I", *words, RET)


def cache_edits(cache, release, built=None):
    """built：已经拼好的 (代码, 符号)，给放代码的地方和缓存不一样的系统用。"""
    host = release.addresses["HOST"]
    code, symbols = built or _host(cache, release)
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
    for library, values in release.values.items():
        exports = next(image.exports for path, image in cache.images.items() if path.endswith("/" + library))
        for symbol, value in values.items():
            body, address = _constant(value), exports[symbol]
            edits.append((address, cache.read(address, len(body)), body))
    base = _base(cache, UPDATER)
    edits.append((base + host, cache.read(base + host, len(code)), code))
    pointer = cache.read(base + release.prefix, 8)          # 高 3 字节是重定位链，低 5 字节是地址
    edits.append((base + release.prefix, pointer, (base + host + symbols["prefix"]).to_bytes(5, "little") + pointer[5:]))
    return edits


class BasebandProduct(SourceOverlay):
    feature = "baseband"
    note = "CommCenter、BBUpdater 认本机的 Mav7 基带"
    release = None              # 14 起填 Release

    def cache_edits(self, ctx, cache):
        return cache_edits(cache, self.release)
