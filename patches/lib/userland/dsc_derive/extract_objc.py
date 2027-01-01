"""抽库时还原 ObjC 元数据（见 extract.py）。

缓存把各库相同的选择子、协议、类型串合并到公共区，并把“读 __objc_selrefs”改成直接算出选择子地址。这里把本库用到、
又不在本库里的都复制到 __EXTRA_OBJC，指针改指复制品。别的库的类不复制，装载时照常绑定到目标系统。
"""
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
import numpy as np

from patches.lib.epitaxy import isa

OPTIMIZED = 8                                           # __objc_imageinfo：缓存优化过
RELATIVE, DIRECT = 0x80000000, 0x40000000               # 方法表：三个 32 位相对偏移；名字直接指选择子
# 结构的大小和其中指针的位置
CLASS, CLASS_DATA, CATEGORY = (40, (0, 8, 16, 24, 32)), (72, range(16, 72, 8)), (48, range(0, 48, 8))
PROTOCOL = 96, (*range(0, 64, 8), 72, 80, 88)
TWO_REGISTERS = {"ldaxp", "ldnp", "ldpsw", "ldxp", "stlxp", "stnp", "stp", "stxp", "ldp"}


def _once(kind):
    """同一个地址只处理一次，记住新地址。"""
    def wrap(method):
        def run(self, address, *args, **options):
            known = self.done.setdefault(kind, {})
            if address not in known:
                known[address] = method(self, address, *args, **options)
            return known[address]
        return run
    return wrap


def _free_address(library):
    """__EXTRA_OBJC 放哪：默认在整个缓存后面，不和任何库的地址混。相对方法表是 32 位的，缓存超过 2 GB 时
    （16 的电话库）够不着，改放缓存里最近的空隙。"""
    used = [s for s in library.segments if s.name != "__LINKEDIT"]
    low, high = min(s.vm for s in used), max(s.end for s in used)
    far = lambda at: max(abs(at - low), abs(at + 0x1000000 - high))
    after = library.cache.end + 0x4000 & ~0x3fff
    if far(after) < 0x7f000000:
        return after
    gaps, end = [], library.cache.maps[0][0]
    for start, stop, *_ in library.cache.maps:
        if start - end >= 0x1000000:
            gaps.append(end + 0x3fff & ~0x3fff)
        end = max(end, stop)
    return min(gaps, key=far, default=after)


class _Metadata:
    def __init__(self, library, opt):
        self.library, self.cache = library, library.cache
        self.base = _free_address(library)
        self.data, self.done, self.selectors = bytearray(), {}, {}
        self.active, self.later = [], []                # 正在处理的类；等类处理完再填的指针 (位置, 类)
        self.image, self.names = opt

    # ---------------------------------------------------------------- 读写

    def load(self, address, shape):
        """读一个结构：指针去掉滑动信息。"""
        size, pointers = shape
        data = bytearray(self.cache.bytes(address, size))
        for at in pointers:
            struct.pack_into("<Q", data, at, self.cache.pointer(address + at))
        return data

    def store(self, address, data):
        """本库里的写回原处，别处的放进新段。返回地址。"""
        if self.library.contains(address):
            self.library.write(address, data)
            return address
        return self.append(data)

    def append(self, data):
        address = self.base + len(self.data)
        self.data += data
        self.data += bytes(-len(data) % 8)
        return address

    def slot(self, address, value):
        """填一个指针，在本库或新段里。"""
        if self.base <= address < self.base + len(self.data):
            struct.pack_into("<Q", self.data, address - self.base, value)
        else:
            self.library.write(address, struct.pack("<Q", value))

    def update(self, data, at, method, *args, **options):
        """data 的 at 处若有指针，换成 method 处理后的新地址。"""
        value = struct.unpack_from("<Q", data, at)[0]
        if value:
            struct.pack_into("<Q", data, at, method(value, *args, **options))

    # ---------------------------------------------------------------- 各种结构

    @_once("string")
    def string(self, address):
        return address if self.library.contains(address) else self.append(self.cache.string(address) + b"\0")

    @_once("blob")
    def blob(self, address, size):
        return address if self.library.contains(address) else self.append(self.cache.bytes(address, size))

    @_once("name")
    def name(self, address):
        """相对方法表的名字指向“选择子的指针”，给它新造一个。"""
        return self.append(struct.pack("<Q", self.string(address)))

    def cls(self, address):
        """返回 (地址, 是不是还没处理完)。"""
        known = self.done.setdefault("class", {})
        if not self.library.contains(address) or address in known:
            return address, False
        if address in self.active:
            return address, True
        self.active.append(address)
        data = self.load(address, CLASS)
        for at in (0, 8):                                               # 元类、父类
            value = struct.unpack_from("<Q", data, at)[0]
            if value and self.cls(value)[1]:
                self.later.append((address + at, value))
        struct.pack_into("<QQ", data, 16, 0, 0)                         # 方法缓存、虚表
        value = struct.unpack_from("<Q", data, 32)[0]
        if value:
            struct.pack_into("<Q", data, 32, self.class_data(value & ~3) | value & 3)
        self.library.write(address, data)
        self.active.remove(address)
        known[address] = address
        return address, False

    @_once("class data")
    def class_data(self, address):
        data = self.load(address, CLASS_DATA)
        self.update(data, 16, self.blob, 1)                             # 强引用布局
        self.update(data, 24, self.string)
        for at, method in ((32, self.methods), (40, self.protocols), (48, self.ivars), (56, self.blob), (64, self.properties)):
            value = struct.unpack_from("<Q", data, at)[0]
            if at in (32, 40, 64) and value & 1:                        # 多个库的分类合在一起的列表，只取本库的
                struct.pack_into("<Q", data, at, self.own_list(value & ~1))
            self.update(data, at, method, *((1,) if at == 56 else ()))
        return self.store(address, data)

    def own_list(self, address):
        size, count = self.cache.words(address, "<II")
        if size != 8:
            raise ValueError(f"合并列表 {address:#x} 每项 {size} 字节")
        for at in range(address + 8, address + 8 + count * 8, 8):
            entry = self.cache.words(at, "<q")[0]
            if entry & 0xffff == self.image and entry >> 16:
                return at + (entry >> 16)
        return 0

    def table(self, address, shape, *fields):
        """8 字节表头（每项大小、个数）加定长项；fields 是 (项内位置, 处理方法, 参数…)。"""
        size, count = self.cache.words(address, "<II")
        if size != shape[0]:
            raise ValueError(f"ObjC 列表 {address:#x} 每项 {size} 字节，应为 {shape[0]}")
        data = bytearray(self.cache.bytes(address, 8))
        for i in range(count):
            row = self.load(address + 8 + i * size, shape)
            for at, method, *args in fields:
                self.update(row, at, method, *args)
            data += row
        return self.store(address, data)

    @_once("ivars")
    def ivars(self, address):
        return self.table(address, (32, (0, 8, 16)), (0, self.blob, 4), (8, self.string), (16, self.string))

    @_once("properties")
    def properties(self, address):
        return self.table(address, (16, (0, 8)), (0, self.string), (8, self.string))

    @_once("protocols")
    def protocols(self, address):
        data = bytearray(self.cache.bytes(address, 8))
        for i in range(struct.unpack("<Q", data)[0]):
            data += struct.pack("<Q", self.protocol(self.cache.pointer(address + 8 + i * 8)))
        return self.store(address, data)

    @_once("protocol")
    def protocol(self, address):
        data = self.load(address, PROTOCOL)
        size, flags = struct.unpack_from("<II", data, 64)
        lists = [a for a in struct.unpack_from("<4Q", data, 24) if a]
        struct.pack_into("<Q", data, 0, 0)
        self.update(data, 8, self.string)
        self.update(data, 16, self.protocols)
        for at in range(24, 56, 8):
            self.update(data, at, self.methods, declared=True)
        self.update(data, 56, self.properties)
        types = struct.unpack_from("<Q", data, 72)[0]
        if types and size >= 80:                                        # 每个方法的完整类型串
            strings = [self.cache.pointer(types + i * 8) for i in range(sum(self.cache.words(a + 4, "<I")[0] for a in lists))]
            packed = b"".join(struct.pack("<Q", self.string(s) if s else 0) for s in strings)
            struct.pack_into("<Q", data, 72, self.store(types, packed))
        if size >= 88:
            self.update(data, 80, self.string)
        if size >= 96:
            self.update(data, 88, self.properties)
        struct.pack_into("<I", data, 68, flags & ~(1 << 30))            # 缓存里的正身标记
        return self.store(address, data[:size])

    @_once("methods")
    def methods(self, address, declared=False):
        """declared：协议里的声明，没有实现。"""
        flags, count = self.cache.words(address, "<II")
        relative, direct, size = flags & 0xffff0000, flags & DIRECT, flags & 0xfffc
        if count and size != (12 if relative else 24):
            raise ValueError(f"方法表 {address:#x} 每项 {size} 字节")
        data = bytearray(struct.pack("<II", (flags & ~DIRECT if relative else flags) & ~3, count))
        targets = []
        for i in range(count):
            at = address + 8 + i * size
            if not relative:
                row = self.load(at, (24, (0, 8, 16)))
                self.update(row, 0, self.string)
                self.update(row, 8, self.string)
                if declared:
                    struct.pack_into("<Q", row, 16, 0)
                data += row
                continue
            name, types, code = self.cache.words(at, "<3i")
            if name:
                base = self.names[0] if self.names[1] or direct and self.names[0] else at
                targets.append((len(data), self.name(base + name)))
            if types:
                targets.append((len(data) + 4, self.string(at + 4 + types)))
            data += struct.pack("<3i", name, types, 0 if declared else code)
        place = address if self.library.contains(address) else self.base + len(self.data)
        for at, target in targets:
            if not -1 << 31 <= target - place - at < 1 << 31:
                raise ValueError(f"{self.library.path}: 离 __EXTRA_OBJC 超过 2 GB，相对方法表写不下")
            struct.pack_into("<i", data, at, target - place - at)
        return self.store(address, data)

    @_once("category")
    def category(self, address):
        data = self.load(address, CATEGORY)
        self.update(data, 0, self.string)
        cls = struct.unpack_from("<Q", data, 8)[0]
        if cls and self.cls(cls)[1]:
            self.later.append((address + 8, cls))
        self.update(data, 16, self.methods)
        self.update(data, 24, self.methods)
        self.update(data, 32, self.protocols)
        self.update(data, 40, self.properties)
        return self.store(address, data)

    # ---------------------------------------------------------------- 入口

    def sections(self):
        own = lambda method: lambda slot, value: method(value) if self.library.contains(value) else None
        def selector(slot, value):
            self.selectors[value] = slot
            self.slot(slot, self.string(value))
        def protocol(slot, value):
            if value:
                self.slot(slot, self.protocol(value))
        def cls(slot, value):
            if value:
                target, busy = self.cls(value)
                self.later.append((slot, value)) if busy else self.slot(slot, target)
        kinds = {"__objc_classlist": own(self.cls), "__objc_catlist": own(self.category), "__objc_protolist": own(self.protocol),
                 "__objc_selrefs": selector, "__objc_protorefs": protocol, "__objc_classrefs": cls, "__objc_superrefs": cls}
        for segment in self.library.segments:
            for section in segment.sections:
                if section["name"] in kinds:
                    for slot in range(section["vm"], section["vm"] + section["size"], 8):
                        kinds[section["name"]](slot, self.cache.pointer(slot))
        for slot, cls in self.later:
            self.slot(slot, cls)


class _Loads:
    """adrp + add 直接算出选择子地址的，改回 adrp + ldr 读 __objc_selrefs。"""

    def __init__(self, library, selectors):
        self.library, self.selectors = library, {a: s for a, s in selectors.items() if not library.contains(a)}
        section = library.section("__text", "__TEXT")
        self.start = section["vm"]
        self.words = np.frombuffer(library.cache.bytes(self.start, section["size"] // 4 * 4), "<u4")
        self.disassembler, self.seen = Cs(CS_ARCH_ARM64, CS_MODE_ARM), {}

    def decode(self, i):
        if i not in self.seen:
            self.seen[i] = "", [""]
            for address, _, name, operands in self.disassembler.disasm_lite(self.words[i:i + 24].tobytes(), self.start + i * 4):
                self.seen[(address - self.start) // 4] = name, [x.strip(" []!") for x in operands.split(",")]
        return self.seen[i]

    def uses(self, start, register):
        """从 start 起，register 没被改写之前用它做加法的指令；沿分支都走一遍。"""
        found, done, queue = set(), set(), [start]
        while queue:
            i = queue.pop()
            if i in done:
                continue
            done.add(i)
            while 0 <= i < len(self.words):
                name, operands = self.decode(i)
                if name == "add" and operands[1] == register:
                    found.add(i)
                if name == "b":
                    queue.append((int(operands[0][1:], 16) - self.start) // 4)
                    break
                if name[:2] == "b." or name in ("cbz", "cbnz", "tbz", "tbnz"):
                    queue.append((int(operands[-1][1:], 16) - self.start) // 4)
                if name in ("ret", "retaa", "retab") or operands[0] == register or name in TWO_REGISTERS and operands[1] == register:
                    break
                i += 1
        return sorted(found)

    def restore(self):
        pages = np.unique(np.array([a & ~0xfff for a in self.selectors], np.int64))
        at = np.flatnonzero((self.words & 0x9f000000) == 0x90000000)
        word = self.words[at].astype(np.int64)
        delta = word >> 3 & 0x1ffffc | word >> 29 & 3
        page = (self.start + at * 4 & ~0xfff) + ((delta ^ 0x100000) - 0x100000 << 12)
        hit = np.isin(page, pages)
        for i, page in zip(at[hit].tolist(), page[hit].tolist()):
            here, target = self.start + i * 4, None
            for use in self.uses(i + 1, self.decode(i)[1][0]):
                add = int(self.words[use])
                slot = self.selectors.get(page + (add >> 10 & 0xfff)) if add & 0xffc00000 == 0x91000000 else None
                if slot is None:
                    continue
                if target is None:
                    target = slot & ~0xfff
                    self.library.write(here, struct.pack("<I", isa.set_adr(int(self.words[i]), here, target)))
                elif slot & ~0xfff != target:
                    continue                                            # 同一条 adrp 够不着，留给 selector_loads 处理
                self.library.write(self.start + use * 4, struct.pack("<I", 0xf9400000 | (slot & 0xff8) << 7 | add & 0x3ff))


def _runtime(library):
    """libobjc 里的全局信息：本库在 ObjC 库列表里的序号；方法名的基准地址，以及是不是所有相对方法表都用它。"""
    cache = library.cache
    image = next(v for path, v in library.index.images.items() if "libobjc.A.dylib" in path)
    section = lambda name: next((v for (_, key), v in image.sections.items() if key == name), None)
    opt = section("__objc_opt_ro")["vm"]
    version = cache.words(opt, "<I")[0]
    if version not in (12, 13, 15, 16):
        raise ValueError(f"不认识的 objc_opt_t 版本 {version}")
    headers = opt + cache.words(opt + (12 if version >= 15 else 8), "<i")[0]
    count, size = cache.words(headers, "<II")
    index = next((i for i in range(count) if headers + 8 + i * size + cache.words(headers + 8 + i * size, "<q")[0] == library.text.vm), None)
    if index is None:
        raise ValueError(f"{library.path}: 不在 libobjc 的库列表里")
    offsets = section("__objc_scoffs")
    if offsets is None:                                                 # 14 及以前没有；tvOS 16 记在 objc_opt_t 里
        return index, (opt + cache.words(opt + 40, "<q")[0] if version == 16 else None, False)
    first = offsets["vm"] + offsets["size"] - 32                        # 有的版本开头多一个版本号
    base, end = cache.pointer(first), cache.pointer(first + 8)
    classes = section("__objc_classlist")
    for slot in range(classes["vm"], classes["vm"] + classes["size"], 8):
        methods = cache.pointer((cache.pointer(cache.pointer(slot) + 32) & ~3) + 32)
        if methods:
            flags = cache.words(methods, "<I")[0]
            if flags & 0xffff0000 and flags & 0xfffc == 12:             # 看第一张相对方法表的名字落在哪
                return index, (base, True) if 0 <= cache.words(methods + 8, "<i")[0] < end - base else (None, False)
    return index, (None, False)


def restore(library):
    info = library.section("__objc_imageinfo")
    if info is None:
        return
    flags = library.cache.words(info["vm"] + 4, "<I")[0]
    if not flags & OPTIMIZED:
        return
    library.write(info["vm"] + 4, struct.pack("<I", flags & ~OPTIMIZED))
    metadata = _Metadata(library, _runtime(library))
    metadata.sections()
    _Loads(library, metadata.selectors).restore()
    library.add_segment(metadata.base, metadata.data)
