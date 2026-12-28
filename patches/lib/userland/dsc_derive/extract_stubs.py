"""抽库时还原桩（见 extract.py）：缓存把跨库的 bl 和桩改成直接跳目标函数，这里改回 bl → 桩 → 符号指针。

靠名字对上：目标地址在依赖库的导出表里叫什么，就找同名的符号指针和桩。
"""
from collections import defaultdict
import struct

import numpy as np

from patches.lib.epitaxy import isa
from patches.lib.userland.dsc_derive.extract import NO_SYMBOL

NORMAL, OPTIMIZED, OTHER = "经过符号指针的桩", "直接跳函数的桩", "别的跳转"
STUBS, POINTERS = 8, (6, 7)                              # 节类型：符号桩；非懒 / 懒符号指针
BR_X16 = 0xd61f0200


class _Names:
    """地址 → [名字]，优先用的排前面。来源：依赖库的导出表（连同再导出的库）、本库的符号表。"""

    def __init__(self, library):
        index, self.at = library.index, {}
        queue = [load["path"] for load in library.image.loads if load["path"] in index.images]
        done, renamed = set(), []
        while queue:
            path = queue.pop()
            if path in done:
                continue
            done.add(path)
            image, ordinals = index.images[path], set()
            for export in image.records:
                if export.address:
                    for offset in (export.address, *((export.other,) if export.flags & 16 else ())):
                        self.at.setdefault(image.address + offset, []).append(export.name)
                if export.flags & 8:
                    ordinals.add(export.other)
                    renamed.append(export)
            queue += [load["path"] for load in image.loads if load["kind"] == 0x8000001f and load["path"] in index.images]
            queue += [image.loads[n - 1]["path"] for n in ordinals if image.loads[n - 1]["path"] in index.images]
        order, first = {}, {}
        for i, (address, names) in enumerate(self.at.items()):
            order[address] = i
            for name in names:
                first.setdefault(name, address)
        for export in renamed:                                          # 换了名字再导出的：新名字优先
            address = first.get(export.import_name) if export.import_name else None
            if address is not None:
                self.at[address].insert(0, export.name)
                if export.name not in first or order[first[export.name]] > order[address]:
                    first[export.name] = address
        for name, address in library.symbols:
            if address and library.contains(address):
                self.at.setdefault(address, []).append(name)

    def __call__(self, address):
        return self.at.get(address)


class _Code:
    """认缓存里的跳转。"""

    def __init__(self, cache):
        self.cache, self.known = cache, {}

    def slot(self, address):
        """adrp x16 + ldr x16 + br x16 读的指针的地址；不是这种桩返回 None。"""
        found = self.cache.where(address)
        if found is None:
            return None
        adrp, ldr, br = struct.unpack_from("<3I", *found)
        if adrp & 0x9f00001f != 0x90000010 or ldr & 0xffc003ff != 0xf9400210 or br != BR_X16:
            return None
        return isa.adr_target(adrp, address) + (ldr >> 10 & 0xfff) * 8

    def step(self, address):
        """(跳到哪, 种类)；不是跳转返回 None。"""
        found = self.cache.where(address)
        if found is None:
            return None
        slot = self.slot(address)
        if slot is not None:
            target = self.cache.pointer(slot)
            if target is not None:
                return target, NORMAL
        first, add, br = struct.unpack_from("<3I", *found)
        if first & 0x9f00001f == 0x90000010 and add & 0xffc003ff == 0x91000210 and br == BR_X16:
            return isa.adr_target(first, address) + (add >> 10 & 0xfff), OPTIMIZED
        resolver = self.resolver(address)
        if resolver:
            return resolver[0], OTHER
        if first & 0xfc000000 == 0x14000000:
            return address + isa.signed(first, 26) * 4, OTHER
        return None

    def final(self, address):
        """一路跟到真正的函数。"""
        if address not in self.known:
            target, seen = address, set()
            while target not in seen:
                seen.add(target)
                step = self.step(target)
                if step is None:
                    break
                target = step[0]
            self.known[address] = target
        return self.known[address]

    def resolver(self, address):
        """stub helper 里现选实现的一段：存参数、bl 选择函数、把结果写进指针、恢复参数、跳过去。返回 (选择函数, 长度)。"""
        found = self.cache.where(address)
        if found is None:
            return None
        data, at = found
        words = struct.unpack_from("<50I", data[at:at + 200].ljust(200, b"\0"))
        if words[0] & 0x7fc00000 != 0x29800000 or words[1] & 0x7f3ffc00 != 0x11000000:
            return None
        end = next((i for i, w in enumerate(words) if w & 0xfe9ff000 == 0xd61f0000), None)
        call = next((i for i, w in enumerate(words[:end]) if w & 0xfc000000 == 0x94000000), None) if end is not None else None
        if call is None or words[call + 1] & 0x9f00001f != 0x90000010 or words[end - 1] & 0x7fc00000 != 0x28c00000:
            return None
        return address + call * 4 + isa.signed(words[call], 26) * 4, end * 4 + 4


def _sections(library, *kinds):
    return [v for s in library.segments for v in s.sections if v["flags"] & 0xff in kinds]


def _reserved(library, section):
    return struct.unpack_from("<II", library.text.data, section["command"] + 68)


def _indirect_name(library, number):
    symbol = library.indirect[number]
    return None if symbol in NO_SYMBOL else library.symbols[symbol][0]


def _bindings(library, field):
    from runtime_libraries import bindings
    info = library.command(0x22, 0x80000022)
    if info is None:
        return []
    offset, size = struct.unpack_from("<II", library.text.data, info + field)
    return bindings(library.link.data, offset - library.link.file, size) if size else []


def _slot(library, record):
    return library.segments[record["segment"]].vm + record["offset"]


def _pointers(library, code, names):
    """名字 → [符号指针的地址]。"""
    bound = {_slot(library, r): r["symbol"] for field in (24, 32) for r in _bindings(library, field)}     # weak、lazy
    found = {}
    for section in _sections(library, *POINTERS):
        first = _reserved(library, section)[0]
        for i in range(section["size"] // 8):
            address = section["vm"] + i * 8
            name = bound.get(address) or _indirect_name(library, first + i)
            if name is None:
                target = library.cache.pointer(address)
                known = names(code.final(target)) if target is not None else None
            else:
                known = [name]
            for name in known or ():
                found.setdefault(name, []).append(address)
    return found


def _helpers(library, code):
    """懒符号指针改回指向自己的 stub helper。"""
    section = library.section("__stub_helper", "__TEXT")
    info = library.command(0x22, 0x80000022)
    if section is None or info is None:
        return
    from runtime_libraries import records
    start, size = struct.unpack_from("<II", library.text.data, info + 32)
    if not size:
        return
    stream = library.link.data[start - library.link.file:start - library.link.file + size]
    address, end = section["vm"] + 24, section["vm"] + section["size"]          # 开头 24 字节是公用的那段
    while address < end:
        ldr, b, offset = library.cache.words(address, "<3I")
        if ldr & 0xbf000000 == 0x18000000 and b & 0xfc000000 == 0x14000000:
            record = next(records(stream, offset, size - offset), None)
            if record:
                library.write(_slot(library, record), struct.pack("<Q", address))
            address += 12
        else:
            resolver = code.resolver(address)
            address += resolver[1] if resolver else 12


def _stubs(library, code, names, pointers):
    """桩改回经过符号指针。返回 名字 → [桩的地址]。"""
    owners, rank, found = defaultdict(list), {}, {}
    for i, (name, slots) in enumerate(pointers.items()):
        rank[name] = i
        for slot in slots:
            if name not in owners[slot]:
                owners[slot].append(name)
    for section in _sections(library, STUBS):
        first, size = _reserved(library, section)
        for i in range(section["size"] // size):
            address = section["vm"] + i * size
            slot, name = code.slot(address), _indirect_name(library, first + i)
            known = [name] if name is not None else owners.get(slot) or names(code.final(address))
            if not known:
                continue
            for name in known:
                found.setdefault(name, []).append(address)
            if slot is None:
                match = min((n for n in known if n in rank), key=rank.get, default=None)
                step = code.step(address)
                if match is not None and step and step[1] == OPTIMIZED:
                    slot = pointers[match][0]
                    library.write(address, struct.pack("<3I", isa.adrp(address, slot, 16), 0xf9400210 | (slot & 0xff8) << 7, BR_X16))
    return found


def _calls(library, code, names, stubs):
    """__text 里跳到库外的 b / bl 改跳本库的桩。"""
    section = library.section("__text", "__TEXT")
    start = section["vm"] - library.text.vm
    words = np.frombuffer(library.text.data, "<u4", section["size"] // 4, start).copy()
    at = np.flatnonzero((words & 0x7c000000) == 0x14000000)
    offset = (words[at] & 0x3ffffff).astype(np.int64)
    target = section["vm"] + at * 4 + (offset - ((offset & 0x2000000) << 1)) * 4
    outside = np.ones(len(at), bool)
    for s in library.segments:
        outside &= (target < s.vm) | (target >= s.end)
    at, target = at[outside], target[outside]
    unique, back = np.unique(target, return_inverse=True)
    place = np.zeros(len(unique), np.int64)
    for i, address in enumerate(unique.tolist()):
        name = next((n for n in names(code.final(address)) or () if n in stubs), None)
        if name is not None:
            place[i] = stubs[name][0]
    place = place[back]
    at, place = at[place > 0], place[place > 0]
    words[at] = (words[at] & 0xfc000000) | ((place - section["vm"] - at * 4 >> 2) & 0x3ffffff).astype(np.uint32)
    library.text.data[start:start + len(words) * 4] = words.tobytes()


def _name_indirect(library, pointers, stubs):
    """间接符号表里名字被抹掉的项，用上面认出来的名字补上符号。"""
    if 0 not in library.indirect:
        return
    link, text = library.link, library.text.data
    count, size = len(library.symbols), library.strings_size
    symbols, strings = bytearray(), bytearray()
    for section in _sections(library, STUBS, *POINTERS):
        first, stride = _reserved(library, section)
        known = {}
        if section["flags"] & 0xff == STUBS:
            table = stubs
        else:
            table, stride = pointers, 8
        for name, addresses in table.items():
            for address in addresses:
                known.setdefault(address, name)
        for i in range(section["size"] // stride):
            name = known.get(section["vm"] + i * stride)
            if library.indirect[first + i] or name is None:
                continue
            library.indirect[first + i] = count
            struct.pack_into("<I", link.data, library.indirect_at + (first + i) * 4, count)
            symbols += struct.pack("<IIQ", size + len(strings), 1, 0)
            strings += name + b"\0"
            count += 1
    end = library.symbols_at + len(library.symbols) * 16
    link.data[end:end + len(symbols)] = symbols
    total, end = len(link.data) + len(strings), library.strings_at + size
    link.data[end:end + len(strings)] = strings
    link.data += library.cache.bytes(link.vm + len(link.data), total - len(link.data)) if total > len(link.data) else b""
    link.size = link.filesize = total
    struct.pack_into("<I", text, library.symtab + 12, count)
    struct.pack_into("<I", text, library.symtab + 20, size + len(strings))
    before = struct.unpack_from("<I", text, library.dysymtab + 28)[0]
    struct.pack_into("<I", text, library.dysymtab + 28, before + count - len(library.symbols))


def relink(library):
    names, code = _Names(library), _Code(library.cache)
    pointers = _pointers(library, code, names)
    _helpers(library, code)
    stubs = _stubs(library, code, names, pointers)
    _calls(library, code, names, stubs)
    _name_indirect(library, pointers, stubs)
