"""从 iOS 共享缓存里抽出一个库，写成能单独解析的 Mach-O。缓存构建时做的优化逐项还原：

  rebase     __DATA 里的指针去掉滑动链（只认 arm64 的 v2 格式，arm64e 的缓存报错）
  linkedit   从合并的 __LINKEDIT 里挑出本库的符号、导出、绑定，重排一份
  stubs      直接跳到别的库的桩和 bl，改回经过本库自己的符号指针
  objc       搬到缓存公共区的类、方法、协议、字符串，复制到新加的 __EXTRA_OBJC 段；写死的选择子地址改回读 __objc_selrefs

读一律读缓存原样，写一律写到各段的副本。
"""
from bisect import bisect_right
import struct

EXTRA = "__EXTRA_OBJC"
PAGE = 0x4000
POINTER = 0xfffffffff                                   # v2 指针的低 36 位是地址
LINKEDIT_DATA = {0x1d, 0x1e, 0x26, 0x29, 0x2b, 0x2e, 0x80000033, 0x80000034}
NO_SYMBOL = {0, 0x40000000, 0x80000000, 0xc0000000}     # 间接符号表里没有名字的项：被抹掉的、LOCAL、ABS


def _u32(data, at):
    return struct.unpack_from("<I", data, at)[0]


class _Cache:
    """缓存原样内容：地址 → (文件, 偏移)，以及指针滑动信息。"""

    def __init__(self, cache):
        main = next(iter(cache._files.values()))
        self.main, self.files = main, list(cache._files.values())
        self.maps = sorted((m.address, m.address + m.size, f.data, m.file_offset - m.address) for f in self.files for m in f.mappings if m.size)
        self.starts = [m[0] for m in self.maps]
        self.end = max(m[1] for m in self.maps)
        self.last = self.maps[0]
        self.slides = []                                # (起, 止, 文件, 文件偏移 - 地址, 滑动信息的文件偏移)
        legacy = main.unpack("<Q", 0x38)[0]
        if legacy:
            m = main.mappings[1]
            self.slides.append((m.address, m.address + m.size, main.data, m.file_offset - m.address, legacy))
        else:
            for f in self.files:
                if not f.has_field(0x138, 8):
                    continue
                offset, count = f.unpack("<II", 0x138)
                for i in range(count):
                    address, size, start, slide = f.unpack("<4Q", offset + i * 56)
                    if slide:
                        self.slides.append((address, address + size, f.data, start - address, slide))
        for *_, data, _, slide in self.slides:
            if _u32(data, slide) != 2:
                raise ValueError(f"只支持 arm64 共享缓存，指针格式是 v{_u32(data, slide)}")

    def where(self, address):
        low, high, data, delta = self.last
        if not low <= address < high:
            i = bisect_right(self.starts, address) - 1
            if i < 0 or address >= self.maps[i][1]:
                return None
            low, high, data, delta = self.last = self.maps[i]
        return data, address + delta

    def bytes(self, address, size):
        data, at = self._mapped(address)
        return data[at:at + size]

    def words(self, address, fmt):
        data, at = self._mapped(address)
        return struct.unpack_from(fmt, data, at)

    def string(self, address):
        data, at = self._mapped(address)
        return data[at:data.find(b"\0", at)]

    def _mapped(self, address):
        found = self.where(address)
        if found is None:
            raise ValueError(f"地址不在共享缓存里：{address:#x}")
        return found

    def pointer(self, address):
        """address 处的指针；不在有滑动信息的区域返回 None。"""
        for low, high, data, delta, _ in self.slides:
            if low <= address < high:
                return struct.unpack_from("<Q", data, address + delta)[0] & POINTER
        return None


class _Segment:
    def __init__(self, info, data):
        self.name, self.vm, self.size, self.file, self.filesize = (info[k] for k in ("name", "vm", "size", "file", "filesize"))
        self.sections, self.data = info["sections"], data

    @property
    def end(self):
        return self.vm + self.size


class Library:
    """抽取中的一个库。"""

    def __init__(self, index, path):
        from runtime_libraries import segments
        self.index, self.path, self.cache = index, path, _Cache(index.cache)
        self.image = index.images[path]
        self.segments = [_Segment(s, None if s["name"] == "__LINKEDIT" else bytearray(index.read(s["vm"], max(s["size"], s["filesize"]))))
                         for s in segments(self.image.header)]
        self.by_name = {s.name: s for s in self.segments}
        self.text, self.link = self.by_name["__TEXT"], self.by_name["__LINKEDIT"]

    # ---------------------------------------------------------------- 读写

    def commands(self):
        from runtime_libraries import commands
        return list(commands(self.text.data))

    def command(self, *kinds):
        return next((at for kind, at, _ in self.commands() if kind in kinds), None)

    def contains(self, address):
        return any(s.vm <= address < s.end for s in self.segments)

    def write(self, address, data):
        for s in self.segments:
            if s.data is not None and s.vm <= address and address + len(data) <= s.vm + len(s.data):
                s.data[address - s.vm:address - s.vm + len(data)] = data
                return
        raise ValueError(f"{self.path}: 写到库外面了 {address:#x}")

    def section(self, name, segment=None):
        return next((v for s in self.segments for v in s.sections if v["name"] == name and segment in (None, s.name)), None)

    # ---------------------------------------------------------------- rebase

    def rebase(self):
        unpack, pack = struct.Struct("<Q").unpack_from, struct.Struct("<Q").pack_into
        for low, high, data, delta, slide in self.cache.slides:
            _, page_size, starts, count, _, _, mask, add = struct.unpack_from("<6I2Q", data, slide)
            keep, shift = ~mask & (1 << 64) - 1, (mask & -mask).bit_length() - 3
            starts = struct.unpack_from(f"<{count}H", data, slide + starts)
            for s in self.segments:
                if s.data is None or not low <= s.vm < high:
                    continue
                out, first, last = s.data, low + delta, len(s.data) - 8
                to_segment = low - s.vm                              # 映射内偏移 → 段内偏移
                for page in range((s.vm - low) // page_size, min((s.end - low + page_size - 1) // page_size, count)):
                    if starts[page] == 0x4000:
                        continue
                    if starts[page] & 0x8000:
                        raise ValueError(f"{self.path}: 滑动信息带附加页，没有实现")
                    at, step = page * page_size + starts[page] * 4, 1
                    while step:
                        raw = unpack(data, first + at)[0]
                        step, value = (raw & mask) >> shift, raw & keep
                        if 0 <= at + to_segment <= last:
                            pack(out, at + to_segment, value + add if value else 0)
                        at += step

    # ---------------------------------------------------------------- linkedit

    def linkedit(self):
        """重排 __LINKEDIT。留下 symbols（新符号表的 [(名字, 地址)]）、indirect（间接符号表）供还原桩时用。"""
        text, base = self.text.data, self.link.file
        source, _ = self.cache.where(self.link.vm)
        info, trie = self.command(0x22, 0x80000022), self.command(0x80000033)
        self.symtab, self.dysymtab = symtab, dysymtab = self.command(2), self.command(0xb)
        symbols_at, _, strings_at = struct.unpack_from("<3I", text, symtab + 8)
        out = bytearray()

        def copy(field):
            offset, size = struct.unpack_from("<II", text, field)
            out.extend(source[offset:offset + size])
            if size:
                struct.pack_into("<I", text, field, base + len(out) - size)

        if info:
            for field in (16, 24, 32, 40):                              # bind、weak、lazy、export
                if field != 40 or not trie:
                    copy(info + field)
        if trie:
            copy(trie + 8)

        self.symbols_at, self.symbols, pool = len(out), [], {b"": 0}
        strings, renumber = bytearray(1), {}

        def symbol(data, at, names):
            name, rest = _string(data, names + _u32(data, at)), data[at + 4:at + 16]
            where = pool.get(name)
            if where is None:
                where = pool[name] = len(strings)
                strings.extend(name + b"\0")
            out.extend(struct.pack("<I", where) + rest)
            self.symbols.append((name, struct.unpack_from("<Q", rest, 4)[0]))

        at, count = struct.unpack_from("<II", text, dysymtab + 56)
        self.indirect = list(struct.unpack_from(f"<{count}I", source, at))
        redacted = self.indirect.count(0)                               # 名字被抹掉的，还原桩时再补，先占好位置
        if redacted:
            symbol(struct.pack("<IIQ", 0, 1, 0) + b"<redacted>\0", 0, 16)
        ranges = [(0, 0)] * 3
        local = self._local_symbols()
        if local:
            data, first, count, names = local
            ranges[0] = len(self.symbols), count
            for i in range(count):
                symbol(data, first + i * 16, names)
        for k, field in ((1, 16), (2, 24)):                             # 导出的、引用的
            first, count = struct.unpack_from("<II", text, dysymtab + field)
            ranges[k] = len(self.symbols), count
            for i in range(first, first + count):
                renumber[i] = len(self.symbols)
                symbol(source, symbols_at + i * 16, strings_at)
        out.extend(bytes(redacted * 16))
        for kind in (0x26, 0x29):                                       # 函数起点、代码里的数据
            at = self.command(kind)
            if at:
                offset, size = struct.unpack_from("<II", text, at + 8)
                struct.pack_into("<I", text, at + 8, base + len(out))
                out.extend(source[offset:offset + size])
        self.indirect = [i if i in NO_SYMBOL else renumber[i] for i in self.indirect]
        self.indirect_at = len(out)
        out.extend(struct.pack(f"<{len(self.indirect)}I", *self.indirect))
        out.extend(bytes(4 if len(out) % 8 else 0))
        self.strings_at, self.strings_size = len(out), len(strings)
        out.extend(strings)
        out.extend(bytes(4 if len(out) % 8 else 0))

        self.link.data, self.link.size, self.link.filesize = out, len(out), len(out)
        struct.pack_into("<4I", text, symtab + 8, base + self.symbols_at, len(self.symbols), base + self.strings_at, len(strings))
        struct.pack_into("<11I", text, dysymtab + 8, *(v for r in ranges for v in r), 0, 0, 0, 0, 0)
        struct.pack_into("<I", text, dysymtab + 56, base + self.indirect_at)
        struct.pack_into("<II", text, dysymtab + 72, 0, 0)

    def _local_symbols(self):
        """本地符号单独放在 .symbols（15 起）或主文件里：(数据, 首项位置, 个数, 字符串池位置)。"""
        main = self.cache.main
        split = main.has_field(0x190, 16)
        file = next((f for f in self.cache.files[1:] if f.uuid == main.data[0x190:0x1a0]), None) if split and len(self.cache.files) > 1 else main
        start = file.unpack("<Q", 0x48)[0] if file else 0
        if not start:
            return None
        nlist, _, names, _, entries, count = file.unpack("<6I", start)
        mine = self.text.vm - main.unpack("<Q", 0xe0)[0] if split else self.cache.where(self.text.vm)[1]
        layout = struct.Struct("<QII" if split else "<III")
        for offset, first, number in layout.iter_unpack(file.data[start + entries:start + entries + count * layout.size]):
            if offset == mine:
                return file.data, start + nlist + first * 16, number, start + names
        return None

    # ---------------------------------------------------------------- 写出

    def _room(self):
        """__EXTRA_OBJC 的段命令要 72 字节：放不下就去掉 LC_UUID 和空的 linkedit 命令。"""
        text = self.text.data
        need = self.text.vm + 32 + _u32(text, 20) + 72 - self.section("__text", "__TEXT")["vm"]
        if need <= 0:
            return
        drop = {}
        for wanted in (lambda kind, at: kind == 0x1b, lambda kind, at: kind in LINKEDIT_DATA and not _u32(text, at + 12)):
            for kind, at, size in self.commands():
                if sum(drop.values()) < need and wanted(kind, at):
                    drop[at] = size
        if sum(drop.values()) < need:
            raise ValueError(f"{self.path}: 头部放不下 {EXTRA} 的段命令")
        area = b"".join(text[at:at + size] for _, at, size in self.commands() if at not in drop)
        text[32:32 + _u32(text, 20)] = area.ljust(_u32(text, 20), b"\0")
        struct.pack_into("<II", text, 16, _u32(text, 16) - len(drop), len(area))

    def add_segment(self, address, data):
        """在 __LINKEDIT 前面插入 __EXTRA_OBJC。"""
        self._room()
        text = self.text.data
        at = next(a for kind, a, _ in self.commands() if kind == 0x19 and text[a + 8:a + 24].rstrip(b"\0") == b"__LINKEDIT")
        count, size = struct.unpack_from("<II", text, 16)
        command = struct.pack("<II16s4Q4I", 0x19, 72, EXTRA.encode(), address, len(data), 0, len(data), 3, 3, 0, 0)
        text[at:32 + size + 72] = command + text[at:32 + size]
        struct.pack_into("<II", text, 16, count + 1, size + 72)
        info = dict(name=EXTRA, vm=address, size=len(data), file=0, filesize=len(data), sections=[])
        self.segments.insert(self.segments.index(self.link), _Segment(info, data))

    def layout(self):
        """各段按 16K 对齐接连摆放，改好所有文件偏移，返回整个文件。"""
        text, out, by_name = self.text.data, bytearray(), {s.name: s for s in self.segments}
        moved = 0
        for kind, at, _ in self.commands():
            if kind != 0x19:
                continue
            s = by_name[bytes(text[at + 8:at + 24]).rstrip(b"\0").decode()]
            shift = len(out) - s.file
            struct.pack_into("<4Q", text, at + 24, s.vm, s.size, len(out), s.filesize)
            for i in range(_u32(text, at + 64)):
                field = at + 72 + i * 80 + 48
                struct.pack_into("<I", text, field, max(_u32(text, field) + shift, 0) & 0xffffffff)
            s.place = len(out)
            out.extend(bytes(s.filesize))
            if s is self.link:
                moved = shift
            else:
                out.extend(bytes(PAGE - len(out) % PAGE))
        fields = {2: (8, 16), 0xb: range(32, 80, 8), 0x22: range(8, 48, 8), 0x80000022: range(8, 48, 8), **dict.fromkeys(LINKEDIT_DATA, (8,))}
        for kind, at, _ in self.commands():
            for field in fields.get(kind, ()):
                value = _u32(text, at + field)
                if value:
                    struct.pack_into("<I", text, at + field, value + moved & 0xffffffff)
        for s in self.segments:
            out[s.place:s.place + s.filesize] = s.data[:s.filesize]
        return bytes(out)


def _string(data, at):
    return bytes(data[at:data.find(b"\0", at)])


def extract(index, path):
    """index 是源缓存的 CacheIndex。返回抽出来的 Mach-O。"""
    from patches.lib.userland.dsc_derive.extract_objc import restore
    from patches.lib.userland.dsc_derive.extract_stubs import relink
    library = Library(index, path)
    library.rebase()
    library.linkedit()
    relink(library)
    restore(library)
    return library.layout()
