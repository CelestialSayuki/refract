"""16 的机型补丁（ios16/rootfs/baseband_product.py）改到 baseband_stack 搬来的独立库上，签名前做。

改什么、代码怎么拼都和 16 一样，只把地址换成独立库里的：
__TEXT      偏移不变；原指令里 adrp、bl 的目标抽库时改过，只核对其余的位。
数据段      各段整体挪了位置。
别的库      缓存里直接跳过去或读合并 GOT，独立库改用自己的桩和 __got 槽。
IMPORTS     四个 DLOAD 函数本库没导入：接几条跳板指令，从 _ETLDLOADCommandSend 的槽按库内距离算过去。
"""
import struct

from patches.device.s5l8960x.ios16.rootfs.baseband_product import BasebandProduct as ios16
from patches.device.s5l8960x.rootfs import baseband_product as base
from patches.lib.epitaxy import isa
from patches.lib.userland.dyld_cache import _same_code

ANCHOR = "_ETLDLOADCommandSend"


def _path(images, library):
    return next(path for path in images if path.endswith("/" + library))


class Library:
    """一个独立库：按「库内偏移」读写，偏移从 __TEXT 起。"""

    def __init__(self, path):
        from runtime_libraries import segments
        self.path, self.data = path, bytearray(path.read_bytes())
        self.segments = segments(bytes(self.data))
        self.base = next(s["vm"] for s in self.segments if s["name"] == "__TEXT")

    def at(self, offset):
        segment = next(s for s in self.segments if s["vm"] <= self.base + offset < s["vm"] + s["filesize"])
        return segment["file"] + self.base + offset - segment["vm"]

    def word(self, offset):
        return struct.unpack_from("<I", self.data, self.at(offset))[0]

    def section(self, segment, name):
        return next(x for s in self.segments if s["name"] == segment for x in s["sections"] if x["name"] == name)

    def slots(self):
        """导入名 → __got 槽的偏移。"""
        from runtime_libraries import bindings, commands
        data = bytes(self.data)
        info = next(p for k, p, _ in commands(data) if k == 0x80000022)
        got, result = self.section("__DATA_CONST", "__got"), {}
        for record in bindings(data, *struct.unpack_from("<II", data, info + 16)):
            address = self.segments[record["segment"]]["vm"] + record["offset"]
            if got["vm"] <= address < got["vm"] + got["size"]:
                result[record["symbol"]] = address - self.base
        return result

    def stubs(self):
        """导入名 → 桩的偏移。"""
        names = {offset: name for name, offset in self.slots().items()}
        section, result = self.section("__TEXT", "__stubs"), {}
        for address in range(section["vm"], section["vm"] + section["size"], 12):
            offset = address - self.base
            page = isa.adr_target(self.word(offset), address)
            slot = page + (self.word(offset + 4) >> 10 & 0xfff) * 8 - self.base
            if slot in names:
                result[names[slot]] = offset
        return result


class View:
    """让公共的 cache_edits 在独立库上用：images、read 和缓存索引一个样子。升级程序按真实地址放（固件前缀指针要用），
    别的库错开，免得地址撞上。"""

    def __init__(self, libraries, cache):
        from types import SimpleNamespace
        self.libraries, self.images = libraries, {}
        for number, (path, library) in enumerate(libraries.items(), 1):
            address = library.base if path.endswith("/" + base.UPDATER) else number << 40
            original = cache.images[path]
            exports = {name: address + vm - original.address for name, vm in original.exports.items() if vm >= original.address}
            self.images[path] = SimpleNamespace(address=address, exports=exports)

    def locate(self, address):
        path = next(p for p, image in sorted(self.images.items(), key=lambda row: -row[1].address) if address >= image.address)
        return self.libraries[path], address - self.images[path].address

    def read(self, address, size):
        library, offset = self.locate(address)
        at = library.at(offset)
        return bytes(library.data[at:at + size])


def _mover(image, library):
    """缓存里升级程序的数据段偏移 → 独立库里的。"""
    moves = []
    for (segment, name), section in image.sections.items():
        if segment == "__TEXT":
            continue
        start = section["vm"] - image.address
        new = library.section(segment, name)["vm"] - library.base
        moves.append((start & ~0xfff, start + section["size"], new - start))

    def move(offset):
        return offset + next(delta for start, end, delta in moves if start <= offset < end)
    return move


def _addresses(cache, image, library, release):
    """release.addresses 换成独立库里的偏移。"""
    from patches.lib.userland.dsc_derive.derive import Resolver
    resolver, stubs, slots = Resolver(cache), library.stubs(), library.slots()
    text, move = next(v for (_, name), v in image.sections.items() if name == "__text"), _mover(image, library)
    end = library.section("__TEXT", "__unwind_info")["vm"] - library.base

    def exported(address):
        location = cache.section_at(address)
        return [name for name, vm in location[0].exports.items() if vm == address] if location else []

    result = {}
    for key, value in release.addresses.items():
        address = image.address + value
        location = cache.section_at(address)
        if key == "CHANNEL" or (text["vm"] - image.address <= value < end):
            result[key] = value
        elif location and location[0].address == image.address:
            result[key] = move(value)
        else:
            name, offset = resolver.symbol(address)
            if name and not offset:                                 # 别的库的函数
                result[key] = next(stubs[n] for n in [name, *exported(address - offset)] if n in stubs)
            else:                                                   # 合并 GOT 里的槽
                target = struct.unpack("<Q", cache.read(address, 8))[0] & 0xfffffffff
                result[key] = next(slots[n] for n in exported(target) if n in slots)
    return result


def _trampolines(cache, view, release):
    """返回 (代码, 符号)：公共部分后面接 IMPORTS 的跳板。"""
    updater = view.libraries[_path(view.images, base.UPDATER)]
    dload = cache.images[_path(view.images, base.DLOAD)]
    slot = updater.slots()[ANCHOR.encode()]
    host = release.addresses["HOST"]
    code, _ = base._host(view, release, dict.fromkeys(base.IMPORTS, 0))
    start = (len(code) + 3) & ~3
    entries = {name: host + start + number * 20 for number, name in enumerate(base.IMPORTS)}
    code, symbols = base._host(view, release, entries)
    code = code.ljust(start, b"\0")
    for name, symbol in base.IMPORTS.items():
        pc = host + len(code)
        delta = dload.exports[symbol] - dload.exports[ANCHOR.encode()]
        if not abs(delta) < 0x10000:
            raise ValueError(f"{symbol} 离 {ANCHOR} 太远: {delta:#x}")
        code += struct.pack("<5I", isa.adrp(pc, slot, 16), 0xf9400210 | (slot & 0xfff) // 8 << 10,      # ldr x16, [slot]
                            0xd2800011 | abs(delta) << 5,                                              # mov x17, #|delta|
                            0x8b110210 if delta >= 0 else 0xcb110210, 0xd61f0200)                      # add/sub；br x16
    if len(code) > release.host_size:
        raise ValueError("baseband_eur4.S 加跳板超出可用空间")
    return code, symbols


def relocate(cache, view, release):
    """16 的 Release → 独立库上的。"""
    path = _path(view.images, base.UPDATER)
    image, updater = cache.images[path], view.libraries[path]
    move = _mover(image, updater)

    def words(library, offset, old, new):
        current = view.libraries[_path(view.images, library)].word(offset)
        if not _same_code(struct.pack("<I", old), struct.pack("<I", current)):
            raise ValueError(f"{library} {offset:#x}: 原指令是 {current:#x}，应为 {old:#x}")
        if old & 0x9f000000 == new & 0x9f000000 == 0x90000000:      # adrp 换目标：目标在数据段，跟着挪
            target = isa.adr_target(new, image.address + offset) - image.address
            new = isa.set_adr(new, updater.base + offset, updater.base + move(target))
        return offset, current, new

    def current(offset, old):
        return words(base.UPDATER, offset, old, old)[1]

    return release._replace(
        addresses=_addresses(cache, image, updater, release),
        hooks=tuple((offset, current(offset, old), name) for offset, old, name in release.hooks),
        boot_call=(release.boot_call[0], current(*release.boot_call)),
        prefix=move(release.prefix),
        personality=tuple(words(base.PERSONALITY, *item) for item in release.personality),
        edits={library: tuple(words(library, *item) for item in items) for library, items in release.edits.items()},
    )


def apply(cache_path, built):
    """built：{缓存里的库路径: 派生出的独立库}，就地改。"""
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    release = ios16.release
    names = {base.PERSONALITY, base.UPDATER, base.DLOAD, *release.edits, *release.values}
    libraries = {path: Library(built[path]) for path in (_path(built, name) for name in sorted(names))}
    with CacheIndex(cache_path) as cache:
        view = View(libraries, cache)
        moved = relocate(cache, view, release)
        edits = base.cache_edits(view, moved, _trampolines(cache, view, moved))
    for address, before, after in edits:
        library, offset = view.locate(address)
        at = library.at(offset)
        if library.data[at:at + len(before)] != before:
            raise ValueError(f"{library.path.name} {offset:#x}: 改动重叠")
        library.data[at:at + len(after)] = after
    for library in libraries.values():
        library.path.write_bytes(library.data)
