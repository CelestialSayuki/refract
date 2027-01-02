"""把一批文件排成一个 APFS 容器镜像，边读边发，不在电脑上落盘。

苹果刷机（asr）的做法：镜像当成一个大文件顺序写进目标卷，再由 ramdisk 自带的 apfs_invert 把里面的卷翻成外面的卷，只改元数据，
数据块留在原地。逐个新建几十万个小文件时，时间都花在设备端的元数据操作上，这样就省掉了。

设备端的接收程序是 device/refract-image.c：镜像分段压缩着发过去，解压后写到对应位置（苹果也是传压缩的、在设备上解）。

这里只生成镜像：边扫文件边排块号，排好的数据马上能按偏移读出来发走（ready 之前的部分）；目录树留在内存里，扫完接在最后
（属主照实写，不用 root）。断线就重发那一段。空容器由 newfs_apfs 建（稀疏文件，几 MB），我们的树和数据接在它后面，再改卷超级块指过去。
空闲块表（spaceman）没有更新，所以镜像自己过不了 fsck，也不能直接挂载；apfs_invert -f 不看它，翻出来的卷是完整的。
透明压缩（decmpfs）的文件按原始压缩数据写，同 core/decmpfs。格式见苹果的 Apple File System Reference。
"""
import ctypes
import io
import os
import stat
import struct
import subprocess
import tempfile
import unicodedata
from bisect import bisect_right
from itertools import accumulate
from pathlib import Path
from types import SimpleNamespace

from . import decmpfs, rootread
from .apfs import ALLOC_COUNT_OFF, BS, FEATURES_OFF, NEXT_OBJ_ID_OFF, ROLE_OFF
from .iosbuild import build_macho

DIR, REG, LNK = 4, 8, 10
T_INODE, T_XATTR, T_SIBLING, T_DSTREAM, T_EXTENT, T_DREC, T_SIBLING_MAP = 3, 4, 5, 6, 8, 9, 12
ROOT, PRIVATE = 2, 3
SEGMENT = 4 << 20                    # 一段多大，单独压缩
LIMIT = 32 << 30                     # 镜像最大多少字节
CASE_INSENSITIVE = 1                 # apfs_incompatible_features
SF_FIRMLINK = 0x00800000             # sys/stat.h, j_inode_val_t.bsd_flags
FIRMLINK_EA_NAME = b"com.apple.fs.firmlink"
# 卷超级块里的偏移
SB_INCOMPAT, SB_OMAP, SB_EXTENTS, SB_SNAPS = 0x38, 0x80, 0x90, 0x98


def _crc32c_table():
    table = []
    for n in range(256):
        for _ in range(8):
            n = n >> 1 ^ (0x82F63B78 if n & 1 else 0)
        table.append(n)
    return table


CRC32C = _crc32c_table()


def name_key(name, fold):
    """目录项的键：名字规范化后的 CRC-32C 低 22 位、UTF-8 长度（含结尾 0）。"""
    text = unicodedata.normalize("NFD", name)
    if fold:
        text = unicodedata.normalize("NFD", text.casefold())
    crc = 0xFFFFFFFF
    for byte in text.encode("utf-32-le", "surrogatepass"):
        crc = CRC32C[(crc ^ byte) & 0xFF] ^ crc >> 8
    return (crc & 0x3FFFFF) << 10 | len(os.fsencode(name)) + 1


def _pad8(data):
    return data + bytes(-len(data) % 8)


def _xfields(*fields):
    """(类型, 标志, 数据)…"""
    head = b"".join(struct.pack("<BBH", kind, flags, len(data)) for kind, flags, data in fields)
    body = b"".join(_pad8(data) for _, _, data in fields)
    return struct.pack("<HH", len(fields), len(body)) + head + body


def _blocks(size):
    return -(-size // BS)


def _checksum(body):
    """补上 Fletcher-64（同 Apfs.fletcher64，几万个节点时快得多）。"""
    words, mod = struct.unpack("<1022I", body), 0xFFFFFFFF
    s1, s2 = sum(words), sum(accumulate(words))
    low = mod - (s1 + s2) % mod
    return struct.pack("<II", low, mod - (s1 + low) % mod) + body


def _dstream(size):
    return struct.pack("<5Q", size, _blocks(size) * BS, 0, size, 0)


def _omap_items(places, xid):
    return [(struct.pack("<QQ", oid, xid), struct.pack("<IIQ", 0, BS, at)) for oid, at in sorted(places.items())]


def _table(count, item, fixed):
    """count 项的节点，目录表占多少字节。照系统自己建的树：定长的按装满预留，不定长的按 8 项取整。"""
    return (BS - 56) // (4 + len(item[0]) + len(item[1])) * 4 if fixed else max(-(-count // 8), 1) * 64


def _levels(items, fixed=False):
    """把 [(键, 值)] 分进各层节点，从叶子到根：[[每个节点的 (键, 值)]…]。上层节点的值是下层的对象号，写的时候才填。"""
    levels, room = [], BS - 56
    while True:
        groups, used = [[]], 0
        for item in items:
            size = len(item[0]) + len(item[1])
            if used + size + _table(len(groups[-1]) + 1, item, fixed) > room:
                groups.append([])
                used = 0
            groups[-1].append(item)
            used += size
        if len(groups) == 1 and items and used + _table(len(items), items[0], fixed) > room - 40:
            groups = [items[:-1], items[-1:]]               # 根节点末尾还要放 40 字节的树信息
        levels.append(groups)
        if len(groups) == 1:
            return levels
        items = [(group[0][0], bytes(8)) for group in groups]


def expand(root, paths):
    """目录展开成里面的全部条目（含目录自己），都相对 root。"""
    for path in paths:
        yield os.path.normpath(path)
        top = os.path.join(root, path)
        if os.path.isdir(top) and not os.path.islink(top):
            for base, dirs, files in rootread.walk(top):
                base = os.path.relpath(base, root)
                for name in (*dirs, *files):
                    yield os.path.normpath(os.path.join(base, name))


class Image:
    def __init__(self, volume):
        """volume：要翻成的那个卷的超级块。大小写规则和 inode 起点照它的（macOS 卷组的 System 从高位区间编号，不能和 Data 相撞）。"""
        self.target = volume
        self.fold = bool(struct.unpack_from("<Q", volume, SB_INCOMPAT)[0] & CASE_INSENSITIVE)
        self.records = []            # ((对象号, 类型, 排序键…), 键, 值)
        self.extents = []            # (起始块, 对象号, 字节数, 读内容的函数)
        self.counts = [0, 0, 0, 0]   # 文件、目录、符号链接、其他
        self.next_id = struct.unpack_from("<Q", volume, NEXT_OBJ_ID_OFF)[0]
        self._starts = []
        # 数据从哪块开始：容器前面固定结构的大小随容器大小变，按上限留
        self.base = self.next_block = self._template(LIMIT // BS)
        self.ready = self.base * BS  # 数据排到哪了（字节）：这之前的可以读
        self.size = None             # finish 之后才有
        self.expected = 0            # 按文件占用估的总大小，报进度用

    # ---- 空容器 ----
    def _template(self, blocks):
        """用一个稀疏文件建 blocks 块的空容器，把有内容的块读进内存。"""
        with tempfile.TemporaryDirectory(prefix="refract-apfs-") as work:
            path = Path(work) / "empty.raw"
            with open(path, "wb") as f:
                f.truncate(blocks * BS)
            out = subprocess.run(["hdiutil", "attach", "-nomount", "-imagekey", "diskimage-class=CRawDiskImage", str(path)],
                                 check=True, capture_output=True, text=True).stdout
            disk = out.split()[0]
            try:
                subprocess.run(["newfs_apfs", "-i" if self.fold else "-e", "-v", "refract", disk], check=True, capture_output=True)
            finally:
                subprocess.run(["hdiutil", "detach", disk], check=True, capture_output=True)
            self.meta, at = {}, 0
            with open(path, "rb") as f:
                while True:
                    try:
                        at = os.lseek(f.fileno(), at, os.SEEK_DATA)
                    except OSError:
                        break
                    end = os.lseek(f.fileno(), at, os.SEEK_HOLE)
                    for n in range(at // BS, end // BS):
                        block = os.pread(f.fileno(), BS, n * BS)
                        if any(block):
                            self.meta[n] = block
                    at = end
        nx = max((b for b in self.meta.values() if b[32:36] == b"NXSB"), key=lambda b: struct.unpack_from("<Q", b, 16)[0])
        self.xid, omap_at = struct.unpack_from("<Q", nx, 16)[0], struct.unpack_from("<Q", nx, 0xA0)[0]
        omap = self.meta[omap_at]
        (_, volume_at), = self._omap_entries(omap)
        volume = self.meta[volume_at]
        inner_at, extents_at, snaps_at = (struct.unpack_from("<Q", volume, at)[0] for at in (SB_OMAP, SB_EXTENTS, SB_SNAPS))
        inner = self.meta[inner_at]
        (self.root_oid, root_at), = self._omap_entries(inner)
        # 卷的几个对象散在容器中间，搬到固定结构后面（finish 重写），后面的块全归我们
        trees = [struct.unpack_from("<Q", block, 48)[0] for block in (omap, inner)]
        self.old = dict(omap=omap, maps=self.meta[trees[0]], volume=volume, inner=inner, inner_maps=self.meta[trees[1]],
                        root=self.meta[root_at], extents=self.meta[extents_at], snaps=self.meta[snaps_at])
        fixed = min(omap_at, volume_at, inner_at, extents_at, snaps_at, root_at, *trees)
        self.meta = {n: b for n, b in self.meta.items() if n < fixed}
        return max(self.meta) + 1

    def _omap_entries(self, omap):
        root = self.meta[struct.unpack_from("<Q", omap, 48)[0]]
        count, table = struct.unpack_from("<I", root, 36)[0], struct.unpack_from("<H", root, 42)[0]
        for i in range(count):
            key, value = struct.unpack_from("<HH", root, 56 + 4 * i)
            yield (struct.unpack_from("<Q", root, 56 + table + key)[0],
                   struct.unpack_from("<Q", root, BS - 40 - value + 8)[0])

    # ---- 记录 ----
    def new_id(self):
        self.next_id += 1
        return self.next_id - 1

    def add(self, oid, kind, order, key, value):
        self.records.append(((oid, kind, *order), struct.pack("<Q", kind << 60 | oid) + key, value))

    def stream(self, oid, size, read):
        if size:
            self.extents.append((self.next_block, oid, size, read))
            self._starts.append(self.next_block)
            self.add(oid, T_EXTENT, (0,), bytes(8), struct.pack("<3Q", _blocks(size) * BS, self.next_block, 0))
            self.next_block += _blocks(size)
            self.ready = self.next_block * BS

    def xattr(self, oid, name, value, flags=2):
        key = name + b"\0"
        self.add(oid, T_XATTR, (name,), struct.pack("<H", len(key)) + key, struct.pack("<HH", flags, len(value)) + value)

    def entry(self, parent, name, oid, kind, sibling=None, when=0):
        key, raw = name_key(name, self.fold), os.fsencode(name) + b"\0"
        value = struct.pack("<QQH", oid, when, kind)
        if sibling is not None:
            value += _xfields((1, 2, struct.pack("<Q", sibling)))
        self.add(parent, T_DREC, (key >> 10, raw),         # 哈希相同的按名字排，不看长度
                 struct.pack("<I", key) + raw, value)

    def inode(self, oid, parent, name, st, *, links, flags=0, size=None, owner=None, fork=False):
        when, owner = st.st_mtime_ns, owner or (st.st_uid, st.st_gid)
        fields = [(4, 2, os.fsencode(name) + b"\0")]
        if size is not None:
            fields.append((8, 0x20, _dstream(size)))
        self.add(oid, T_INODE, (), b"", struct.pack(
            "<7Qi3I2I2HQ", parent, oid, when, when, when, when, 0x4000 if fork else 0x8000, links, 0, 1, flags,
            *owner, st.st_mode, 0, 0) + _xfields(*fields))

    # ---- 文件树 ----
    def tree(self, source, paths, layer=None, *, firmlinks=None, graft=None, replace=None, skip=()):
        """paths：相对 source 的条目，不递归（目录写自己，父目录自动补上）。根目录的属性取 source 自己的。
        layer：盖在上面的一层文件（目录），属主统一 root:wheel；source 里也有的目录仍照 source。
        firmlinks：System 目录 → Data 目录，均相对各自的卷根。
        graft：{卷内目录: 本地目录}，整棵接到那里，属主照原样。skip：其中不要的（卷内路径）。
        replace：{卷内文件: 本地文件}，内容换成它，属主、权限、时间仍照原件。"""
        source = os.path.abspath(source)
        firmlinks = firmlinks or {}
        graft, replace = graft or {}, replace or {}
        names, links, stats, added, hosts = {}, {}, {}, set(), {}

        def entries():
            # 即使整个目录为空或里面的文件全由覆盖层提供，也要保留源目录。
            for path, target in firmlinks.items():
                for part in (path, target):
                    if any(s in ("", ".", "..") for s in part.split("/")) or "\0" in part:
                        raise ValueError(f"firmlink 路径无效：{part!r}")
                yield source, path
            for path in paths:
                yield source, path
            for path in expand(layer, ["."]) if layer else ():
                yield layer, path
            for prefix, top in graft.items():
                for path in expand(top, ["."]):
                    path = os.path.normpath(os.path.join(prefix, path))
                    if path not in skip:
                        yield source, path

        def grafted(path):
            for prefix, top in graft.items():
                if path == prefix or path.startswith(prefix + "/"):
                    return os.path.normpath(os.path.join(top, os.path.relpath(path, prefix)))

        for root, path in entries():
            path = os.path.normpath(path)
            while path not in stats:
                here = grafted(path)
                if here is None:
                    here = os.path.join(root, path)
                    if root != source and not (os.path.isdir(here) and os.path.isdir(os.path.join(source, path))):
                        added.add(path)
                    else:
                        here = os.path.join(source, path)
                if not os.path.lexists(here) and any(prefix.startswith(path + "/") for prefix in graft):
                    # 嫁接点的上级目录系统镜像里没有：补一个 root:wheel 的
                    st = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0, st_gid=0, st_nlink=1,
                                         st_mtime_ns=rootread.lstat(source).st_mtime_ns)
                else:
                    st = rootread.lstat(here)
                if path in replace:
                    new, here = os.stat(replace[path]), replace[path]
                    st = SimpleNamespace(st_mode=st.st_mode, st_uid=st.st_uid, st_gid=st.st_gid, st_mtime_ns=st.st_mtime_ns,
                                         st_nlink=1, st_size=new.st_size, st_blocks=new.st_blocks, st_flags=0,
                                         st_dev=new.st_dev, st_ino=new.st_ino)
                stats[path], hosts[path] = st, here
                if path in firmlinks and not stat.S_ISDIR(st.st_mode):
                    raise ValueError(f"firmlink 源不是目录：{path}")
                if path == ".":
                    break
                parent, name = os.path.split(path)
                names.setdefault(parent or ".", []).append(name)
                if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                    links.setdefault((st.st_dev, st.st_ino), []).append(path)
                path = parent or "."
        self.expected = sum(getattr(st, "st_blocks", 0) for st in stats.values()) * 512
        linked, pending = {}, [(".", ROOT, 1, "root")]
        for path, oid, parent, name in pending:                 # 广度优先：同一目录的文件数据挨着
            children = sorted(names.get(path, ()))
            self.inode(oid, parent, name, stats[path], links=len(children), owner=(0, 0) if path in added else None,
                       flags=SF_FIRMLINK if path in firmlinks else 0)
            if path in firmlinks:
                # 原版 System 的 firmlink 用内嵌属性（0x2），目标带结尾 NUL。
                self.xattr(oid, FIRMLINK_EA_NAME, os.fsencode(firmlinks[path]) + b"\0")
            for child in children:
                rel = child if path == "." else f"{path}/{child}"
                st = stats[rel]
                if stat.S_ISDIR(st.st_mode):
                    sub = self.new_id()
                    self.entry(oid, child, sub, DIR)
                    self.counts[1] += 1
                    pending.append((rel, sub, oid, child))
                    continue
                group = links[st.st_dev, st.st_ino] if stat.S_ISREG(st.st_mode) and st.st_nlink > 1 else ()
                file = linked.get((st.st_dev, st.st_ino)) if group else None
                if file is None:
                    file = self.new_id()
                    self._file(hosts[rel], file, oid, child, st, max(len(group), 1),
                               (0, 0) if rel in added else None)
                    if group:
                        linked[st.st_dev, st.st_ino] = file
                sibling = None
                if len(group) > 1:
                    sibling, raw = self.new_id(), os.fsencode(child) + b"\0"
                    self.add(file, T_SIBLING, (sibling,), struct.pack("<Q", sibling), struct.pack("<QH", oid, len(raw)) + raw)
                    self.add(sibling, T_SIBLING_MAP, (), b"", struct.pack("<Q", file))
                self.entry(oid, child, file, stat.S_IFMT(st.st_mode) >> 12, sibling)
        self.entry(1, "root", ROOT, DIR)
        self.entry(1, "private-dir", PRIVATE, DIR)
        root = stats["."]
        if missing := set(replace) - stats.keys():
            raise ValueError(f"要替换的文件不在镜像里：{sorted(missing)[0]}")
        self.inode(PRIVATE, 1, "private-dir", SimpleNamespace(st_mode=0o40700, st_uid=0, st_gid=0, st_mtime_ns=root.st_mtime_ns), links=0)

    def _file(self, path, oid, parent, name, st, links, owner):
        if stat.S_ISLNK(st.st_mode):
            self.counts[2] += 1
            self.inode(oid, parent, name, st, links=1, owner=owner)
            self.xattr(oid, b"com.apple.fs.symlink", os.fsencode(os.readlink(rootread.readable(path))) + b"\0", 6)
            return
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{path}：不是普通文件、目录或符号链接")
        self.counts[0] += 1
        header, fork = (decmpfs.raw_info(path, st) if decmpfs.enabled() else None) or (None, 0)
        if header is None:
            self.inode(oid, parent, name, st, links=links, size=st.st_size or None, owner=owner)
            if st.st_size:
                self.add(oid, T_DSTREAM, (), b"", struct.pack("<I", 1))
                self.stream(oid, st.st_size, lambda: _open(path, st.st_size))
            return
        self.inode(oid, parent, name, st, links=links, flags=stat.UF_COMPRESSED, fork=bool(fork), owner=owner)
        self.xattr(oid, decmpfs.DECMPFS, header)
        if fork:
            data = self.new_id()
            key = decmpfs.RESOURCE_FORK + b"\0"
            self.add(oid, T_XATTR, (decmpfs.RESOURCE_FORK,), struct.pack("<H", len(key)) + key,
                     struct.pack("<HHQ", 1, 48, data) + _dstream(fork))
            self.stream(data, fork, lambda: decmpfs.read_fork(path, fork))

    # ---- B 树 ----
    def _seal(self, at, body):
        self.meta[at] = _checksum(body[8:].ljust(BS - 8, b"\0"))

    def _node(self, level, items, *, root, oid, kind, subtype, info, fixed=None):
        """items：[(键, 值)]。fixed：定长键值时目录表只记偏移。"""
        flags = (1 if root else 0) | (0 if level else 2) | (4 if fixed else 0)
        table, keys, end = b"", b"", 0
        chunks = []
        for key, value in items:
            end += len(value)
            table += struct.pack("<HH", len(keys), end) if fixed else struct.pack("<4H", len(keys), len(key), end, len(value))
            keys += key
            chunks.append(value)
        table = table.ljust(_table(len(items), items[0] if items else None, fixed), b"\0")
        values = b"".join(reversed(chunks))
        free = BS - 56 - len(table) - len(keys) - len(values) - len(info)
        head = struct.pack("<QQQII", 0, oid, self.xid, kind, subtype) + struct.pack(
            "<HHI2H2H4H", flags, level, len(items), 0, len(table), len(keys), free, 0xFFFF, 0, 0xFFFF, 0)
        return head + table + keys + bytes(free) + values + info

    def _block(self, body):
        self.next_block += 1
        self._seal(self.next_block - 1, bytes(body))
        return self.next_block - 1

    def _move(self, block):
        """物理对象：对象号就是块号。"""
        return self._block(block[:8] + struct.pack("<Q", self.next_block) + block[16:])

    def _omap(self, omap, template, places):
        """{虚拟对象号: 块号} 写成对象表，返回它的块号。"""
        tree = self.btree(_levels(_omap_items(places, self.xid), True), 0xB, template, fixed=True)
        return self._move(omap[:48] + struct.pack("<Q", tree) + omap[56:])

    def btree(self, levels, subtype, template, *, virtual=None, fixed=False):
        """写一棵分好节点的树（_levels），返回根的对象号。template：空容器里同一种树的根，沿用它的树信息（标志、键值长度）。
        virtual：给节点分配虚拟对象号、并记下 {对象号: 块号} 的字典；否则对象号就是块号。"""
        kind, root_oid, info = struct.unpack_from("<I", template, 24)[0], struct.unpack_from("<Q", template, 8)[0], bytearray(template[-40:])
        leaves = levels[0]
        longest = [max((len(item[i]) for group in leaves for item in group), default=0) for i in (0, 1)]
        struct.pack_into("<2I2Q", info, 16, *longest, sum(map(len, leaves)), sum(map(len, levels)))
        below = iter(())
        for level, groups in enumerate(levels):
            last, oids = level == len(levels) - 1, []
            for group in groups:
                block = self.next_block
                oid = block
                if virtual is not None:
                    oid = root_oid if last else root_oid + 1 + len(virtual)
                    virtual[oid] = block
                items = [(key, struct.pack("<Q", next(below))) for key, _ in group] if level else group
                self._block(self._node(level, items, root=last, oid=oid, kind=kind if last else kind + 1, subtype=subtype,
                                       info=bytes(info) if last else b"", fixed=fixed))
                oids.append(oid)
            below = iter(oids)
        return oid

    def finish(self):
        """扫完了：排好目录树和超级块。之后 size 是镜像字节数，全部能读。"""
        self.records.sort(key=lambda r: r[0])
        files = _levels([(k, v) for _, k, v in self.records])
        extents = _levels([(bytes(8), bytes(20)) for _ in self.extents])
        places = dict.fromkeys(range(sum(map(len, files))), 0)
        nodes = [sum(map(len, levels)) for levels in (files, extents, _levels(_omap_items(places, 0), True))]
        data = self.next_block - self.base
        total = self.next_block + sum(nodes) + 5            # 卷对象表、快照表、卷超级块、容器对象表和它的树
        if total * BS > LIMIT or self._template(total) > self.base:
            raise ValueError(f"镜像太大：{total * BS >> 20} MiB")
        old, places = self.old, {}
        del self.records
        self.btree(files, 0xE, old["root"], virtual=places)
        extents = self.btree(_levels([(struct.pack("<Q", 2 << 60 | at), struct.pack("<QQI", 1 << 60 | _blocks(size), oid, 1))
                                      for at, oid, size, _ in self.extents]), 0xF, old["extents"])
        volume = bytearray(old["volume"])
        for at, size in (FEATURES_OFF, 8), (ROLE_OFF, 2):       # 翻完用的是镜像里这份
            volume[at:at + size] = self.target[at:at + size]
        struct.pack_into("<Q", volume, SB_OMAP, self._omap(old["inner"], old["inner_maps"], places))
        struct.pack_into("<2Q", volume, SB_EXTENTS, extents, self._move(old["snaps"]))
        struct.pack_into("<5Q", volume, NEXT_OBJ_ID_OFF, self.next_id, *self.counts)
        struct.pack_into("<Q", volume, ALLOC_COUNT_OFF, data + sum(nodes) + 2)
        omap = self._omap(old["omap"], old["maps"], {struct.unpack_from("<Q", volume, 8)[0]: self._block(volume)})
        if self.next_block != total:
            raise RuntimeError(f"块数和预计的不一样：{self.next_block} / {total}")
        for at, block in list(self.meta.items()):
            if block[32:36] == b"NXSB":
                self._seal(at, block[:0x58] + struct.pack("<Q", self.root_oid + len(places) + 1) + block[0x60:0xA0] + struct.pack("<Q", omap) + block[0xA8:])
        self.ready = self.size = total * BS

    # ---- 读 ----
    def send(self, out, offset, length):
        """把 [offset, offset+length) 分段压缩，按 refract-image 的格式写进 out。"""
        for at in range(offset, offset + length, SEGMENT):
            data = io.BytesIO()
            self.write_to(data, at, min(SEGMENT, offset + length - at))
            data = data.getvalue()
            packed = _encode(data)
            out.write(struct.pack("<QII", at, len(data), len(packed)))
            out.write(packed)

    def write_to(self, out, offset, length):
        """把镜像的 [offset, offset+length) 写进 out；两者都按块对齐。finish 之前只能读 base 到 ready 之间的。"""
        at, end = offset // BS, (offset + length) // BS
        i = max(bisect_right(self._starts, at) - 1, 0)
        while at < end:
            while i < len(self.extents) and self._starts[i] + _blocks(self.extents[i][2]) <= at:
                i += 1
            if i == len(self.extents) or at < self._starts[i]:
                stop = min(end, self._starts[i] if i < len(self.extents) else end)
                out.write(b"".join(self.meta.get(n, bytes(BS)) for n in range(at, stop)))
                at = stop
                continue
            start, _, size, read = self.extents[i]
            skip, want = (at - start) * BS, (min(end, start + _blocks(size)) - at) * BS
            with read() as f:
                f.seek(skip)
                left = min(want, size - skip)
                while left:
                    data = f.read(min(left, 1 << 20))
                    if not data:
                        raise OSError(f"读到一半没有内容了：块 {start}，还差 {left} 字节")
                    out.write(data)
                    left -= len(data)
            out.write(bytes(want - min(want, size - skip)))
            at += want // BS


_compression = None
LZFSE = 0x801


def _encode(data):
    """LZFSE 压缩；压不小就原样返回。"""
    global _compression
    if _compression is None:
        lib = ctypes.CDLL("/usr/lib/libcompression.dylib")
        lib.compression_encode_buffer.restype = ctypes.c_size_t
        lib.compression_encode_buffer.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
        _compression = lib
    out = ctypes.create_string_buffer(len(data))
    size = _compression.compression_encode_buffer(out, len(data), data, len(data), None, LZFSE)
    return out.raw[:size] if 0 < size < len(data) else data


def helper(ctx):
    """编译设备端接收程序，每次运行编一次。"""
    if not hasattr(ctx, "_image_helper"):
        output = Path(ctx.wk("refract-image"))
        build_macho(Path(ctx.local("core/device/refract-image.c")), output, optimize="-Os", cflags=("-Wall", "-Werror", "-lcompression"))
        subprocess.run(["codesign", "-s", "-", "-f", str(output)], check=True, capture_output=True)
        ctx._image_helper = str(output)
    return ctx._image_helper


def _open(path, size):
    f = open(rootread.readable(path), "rb")
    if os.fstat(f.fileno()).st_size != size:
        f.close()
        raise OSError(f"{path}：大小和扫描时不一样")
    return f
