"""native.c 的编译与调用：序列对齐（等价于 difflib）、函数特征、批量相似度、保序对齐、投票。"""
import ctypes
from collections import namedtuple
from ctypes import POINTER, byref, c_double, c_int, c_int64, c_uint8, c_uint32, c_uint64, c_void_p
from pathlib import Path

import numpy as np

from core import native
from patches.lib import parallel

SOURCE = Path(__file__).with_name("native.c")

MASK = (1 << 64) - 1
Match = namedtuple("Match", "a b size")
TEXT = np.dtype([("lo", "<u8"), ("hi", "<u8"), ("length", "<i8")])
PAIRED = np.dtype([("a", "<u8"), ("b", "<u8"), ("why", "<i8"), ("votes", "<i8"), ("second", "<i8"), ("order", "<i8"), ("sim", "<f8")])
AGREED = np.dtype([("x", "<u8"), ("y", "<u8"), ("n", "<i8"), ("second", "<i8")])
MET = np.dtype([("a", "<i8"), ("b", "<i8"), ("width", "<i8")])
USE = np.dtype([("target", "<u8"), ("at", "<u4"), ("kind", "u1"), ("_", "V3")])


class _Row(ctypes.Structure):
    _fields_ = [("va", c_uint64), ("n", c_uint32), ("uses", c_uint32), ("shape", c_void_p), ("sorted", c_void_p), ("use", c_void_p), ("cold", c_uint8)]


ASK = ctypes.CFUNCTYPE(c_int, c_int64, c_int64)


class _Given(ctypes.Structure):
    _fields_ = [("store", c_void_p), ("base", c_void_p), ("raw", c_void_p), ("cells", c_void_p), ("segs", c_int64), ("first", c_void_p), ("size", c_void_p),
                ("open", c_void_p), ("textva", c_void_p), ("text", c_void_p), ("ntext", c_int64), ("known", c_int64)]


Side = namedtuple("Side", "store data first size open textva text")      # match 的一边，见 match.Matcher._side


def _load():
    p, n = c_void_p, c_int64
    return native.load(SOURCE.parent, {
        "blocks": (n, [p, n, p, n, n, p]), "sweep": (n, [p, n, p, p]), "tokens": (None, [p, n, p]),
        "store_new": (p, [p, p, p, p, n]), "store_free": (None, [p]), "store_add": (n, [p, p, p, n, c_int]),
        "store_uses": (n, [p, n, p, p, p, c_int]), "store_info": (None, [p, n, p, p]), "store_row": (POINTER(_Row), [p, n]),
        "score": (c_double, [p, p, n, n]),
        "fingerprints": (None, [p, p, n, p, c_int]), "ratio": (c_double, [p, n, p, n]), "ratios": (None, [p, p, p, p, n, p, c_int]),
        "layouts": (None, [p, p, p, p, p, p, n, p, p, p, p, c_int]),
        "heaviest": (n, [p, p, p, n, p, p, p]),
        "texts": (None, [p, p, p, n, p, n, p]), "text_key": (None, [p, n, p]),
        "match_run": (p, [p, n, n, ASK]), "match_pairs": (n, [p, p]), "match_data": (n, [p, p]), "match_free": (None, [p])})


LIB = _load()


def spare(n):
    """n 件活用几个线程：活少就自己算，不去要核心名额。"""
    return parallel.spare(min(parallel.CORES, 1 + n // 16))


def _at(array):
    return array.ctypes.data


# ---------------------------------------------------------------- 序列对齐

def matching_blocks(a, b, ids=0):
    """两个 uint32 数组 → [(i, j, n)]，等于 difflib 的 get_matching_blocks（autojunk=False）去掉末尾哨兵。
    ids>0：元素都是 0..ids-1 的紧凑编号，长序列走稀疏路径。"""
    out = np.empty((min(len(a), len(b)) + 1, 3), np.int64)
    n = LIB.blocks(_at(a), len(a), _at(b), len(b), ids, _at(out))
    return out[:n].tolist()


class SequenceMatcher:
    """difflib.SequenceMatcher(None, a, b, autojunk=False) 的替身，结果逐条相同。元素只要求可哈希。"""

    def __init__(self, isjunk, a, b, autojunk=False):
        ids = {}
        number = lambda seq: np.array([ids.setdefault(x, len(ids)) for x in seq], np.uint32)
        a, b = number(a), number(b)
        self._sizes, self._blocks = (len(a), len(b)), matching_blocks(a, b, len(ids))

    def get_matching_blocks(self):
        return [Match(*x) for x in self._blocks] + [Match(*self._sizes, 0)]

    def ratio(self):
        total = sum(self._sizes)
        return 2.0 * sum(n for _, _, n in self._blocks) / total if total else 1.0

    def get_opcodes(self):
        return opcodes(self._blocks, *self._sizes)


def opcodes(blocks, la, lb):
    out, i, j = [], 0, 0
    for x, y, n in [*blocks, (la, lb, 0)]:
        if i < x or j < y:
            out.append(("replace" if i < x and j < y else "delete" if i < x else "insert", i, x, j, y))
        if n:
            out.append(("equal", x, x + n, y, y + n))
        i, j = x + n, y + n
    return out


# ---------------------------------------------------------------- 指纹

def base(kernel):
    """内核内容在内存里的地址。内容换过（改过的副本）就重新取。"""
    known = kernel.__dict__.get("_base")
    if known is None or known[0] is not kernel.data:
        known = kernel._base = kernel.data, _at(np.frombuffer(kernel.data, np.uint8))
    return known[1]


def fingerprint(kernel, at):
    key = (c_uint64 * 2)()
    LIB.fingerprints(base(kernel), byref(c_int64(at)), 1, key, 1)
    return key[0] << 64 | key[1] or None


def ratio(a, x, b, y):
    return LIB.ratio(base(a), x, base(b), y)


def fingerprints(data, at):
    """data 里 at（下标数组，-1 = 没有）处各函数的指纹：到第一个 ret 为止的骨架。512 条内没有 ret 的给 None。"""
    at, key = np.ascontiguousarray(at, np.int64), np.empty((len(at), 2), np.uint64)
    with spare(len(at) // 16) as threads:
        LIB.fingerprints(_at(np.frombuffer(data, np.uint8)), _at(at), len(at), _at(key), threads)
    return [k or None for k in (key[:, 0].astype(object) << 64 | key[:, 1].astype(object)).tolist()]


def ratios(a, x, b, y):
    """a[x[i]]、b[y[i]] 两处函数骨架的相似度（difflib 的 ratio）。"""
    x, y, out = np.ascontiguousarray(x, np.int64), np.ascontiguousarray(y, np.int64), np.empty(len(x))
    with spare(len(x) // 4) as threads:
        LIB.ratios(_at(np.frombuffer(a, np.uint8)), _at(x), _at(np.frombuffer(b, np.uint8)), _at(y), len(x), _at(out), threads)
    return out.tolist()


# ---------------------------------------------------------------- 代码

def sweep(w, known):
    """known 是已知起点的指令下标（升序去重）。返回 (起, 止) 下标数组。"""
    if not len(known):
        return np.empty((0, 2), np.int64)
    out = np.empty((len(w), 2), np.int64)
    known = np.append(known, len(w)).astype(np.int64)
    return out[:LIB.sweep(_at(w), len(w), _at(known), _at(out))]


def tokens(w):
    w = np.ascontiguousarray(w, np.uint32)
    out = np.empty(len(w), np.uint32)
    LIB.tokens(_at(w), len(w), _at(out))
    return out


def heaviest(a, b, weight):
    """两列都递增、权重之和最大的一串：下标，从头到尾。"""
    a, b, weight = (np.ascontiguousarray(x, np.float64) for x in (a, b, weight))
    out = np.empty((3, len(a)), np.int64)
    return out[2, :LIB.heaviest(_at(a), _at(b), _at(weight), len(a), _at(out[0]), _at(out[1]), _at(out[2]))][::-1].tolist()


def layouts(old, new, pairs):
    """pairs：[(旧函数, 新函数)]。逐对给 ([(旧偏移, 新偏移, 宽度)], [(旧目标, 新目标)], 票重)，都只看 this：它从 x0 进来，两边统一写法后按骨架对齐，
    同一位置都用它访问内存（或取成员地址）、都带着它调用的才算。票重随对得上的指令比例下降：析构函数逐个释放成员，删掉几个之后剩下的很容易错开一位。"""
    columns = []
    for image, vas in zip((old, new), zip(*pairs)):
        bodies = [image.body(va) for va in vas]
        columns += [np.array([_at(w) for w in bodies], np.uint64), np.array([len(w) for w in bodies], np.int64), np.array(vas, np.uint64)]
    most = np.minimum(columns[1], columns[4])
    first = np.cumsum(most) - most
    out, count, weight = np.empty(int(most.sum()), MET), np.empty(len(pairs), np.int64), np.empty(len(pairs))
    with spare(len(pairs)) as threads:
        LIB.layouts(*map(_at, columns), len(pairs), _at(first), _at(out), _at(count), _at(weight), threads)
    for at, n, w in zip(first.tolist(), count.tolist(), weight.tolist()):
        rows = out[at:at + n].tolist()
        yield [x for x in rows if x[2] >= 0], [(a & MASK, b & MASK) for a, b, width in rows if width < 0], w


_MODULES = {}                                                           # 模块名 → 编号，两个内核共用


class Store:
    """一个内核里全部函数的特征，行号由 row(va) 给出，没算过的现算。"""

    def __init__(self, image, limit=1500):
        self.image, self.limit, self.rows = image, limit, {}
        self.words = [np.ascontiguousarray(image.words[base]) for base, _, _ in image.chunks]
        columns = (np.array([c[0] for c in image.chunks], np.uint64), np.array([_at(w) for w in self.words], np.uint64),
                   np.array([len(w) for w in self.words], np.int64),
                   np.array([_MODULES.setdefault(c[2], len(_MODULES)) for c in image.chunks], np.int64))
        self.handle = c_void_p(LIB.store_new(*map(_at, columns), len(self.words)))
        self.vas = np.empty(0, np.uint64)
        self.sizes, self.cold, self.has_refs = np.empty(0, np.uint32), np.empty(0, np.uint8), np.empty(0, bool)
        starts = [va for found in image.functions.values() for va in found]
        self.uses = self.add(starts)                                    # 全部已知函数的 (目标, 种类, 行号)
        self.starts = np.array(starts, np.uint64)

    def __del__(self):
        LIB.store_free(self.handle)

    def add(self, vas):
        end = self.image.end
        va = np.array(vas, np.uint64)
        stop = np.array([min(end.get(x, x + 4), x + 4 * self.limit) for x in vas], np.uint64)
        with spare(len(vas)) as threads:
            first = LIB.store_add(self.handle, _at(va), _at(stop), len(vas), threads)
        self.rows.update(zip(vas, range(first, first + len(vas))))
        n = LIB.store_uses(self.handle, first, None, None, None, 0)
        target, kind, row = np.empty(n, np.uint64), np.empty(n, np.uint8), np.empty(n, np.int64)
        LIB.store_uses(self.handle, first, _at(target), _at(kind), _at(row), 0)
        call = kind == 1
        target[call] = self.image.resolve_all(target[call])
        LIB.store_uses(self.handle, first, _at(target), None, None, 1)
        size, cold = np.empty(len(vas), np.uint32), np.empty(len(vas), np.uint8)
        LIB.store_info(self.handle, first, _at(size), _at(cold))
        self.vas = np.concatenate((self.vas, va))
        refs = np.zeros(len(vas), bool)
        refs[row[~call] - first] = True
        self.sizes, self.cold, self.has_refs = (np.concatenate(x) for x in ((self.sizes, size), (self.cold, cold), (self.has_refs, refs)))
        return target, kind, row

    def row(self, va):
        row = self.rows.get(va)
        if row is None:
            self.add([va])
            row = self.rows[va]
        return row

    def va(self, row):
        return LIB.store_row(self.handle, row).contents.va

    def refs(self, row):
        """[(骨架位置, 数据地址)]"""
        return [(at, target) for target, at, kind, _ in self.use(row).tolist() if kind == 2] if self.has_refs[row] else []

    def size(self, row):
        return int(self.sizes[row])

    def use(self, row):
        r = LIB.store_row(self.handle, row).contents
        return np.frombuffer(ctypes.string_at(r.use, USE.itemsize * r.uses), USE) if r.uses else np.empty(0, USE)


def score(a, i, b, j):
    return LIB.score(a.handle, b.handle, i, j)


# ---------------------------------------------------------------- 全内核匹配

def _segments(data):
    """[(基址, 字节)] → 三列：基址、内容在哪、多长。"""
    raw = [np.frombuffer(x, np.uint8) for _, x in data]
    return np.array([base for base, _ in data], np.uint64), np.array([_at(x) for x in raw], np.uint64), np.array([len(x) for x in raw], np.int64)


def texts(data, address):
    """address（升序）处的字符串，逐个给 TEXT：length -1 不是字符串；-2 要先抹掉版本号，hi 是原长，抹完用 text_key。"""
    base, raw, size = _segments(data)
    out = np.empty(len(address), TEXT)
    LIB.texts(_at(base), _at(raw), _at(size), len(base), _at(address), len(address), _at(out))
    return out


def text_key(text):
    out = np.empty(1, TEXT)
    LIB.text_key(text, len(text), _at(out))
    return out[0]


def match(old, new, modules, tell=None):
    """两边各一个 Side → (PAIRED 数组，按配上的先后；AGREED 数组，按头一次得票的先后)。tell(配上几个)：边配边报。"""
    given, keep = (_Given * 2)(), []
    for slot, side in zip(given, (old, new)):
        base, raw, size = _segments(side.data)
        columns = [base, raw, size // 8, side.first, side.size, np.ascontiguousarray(side.open, np.uint8), side.textva, side.text]
        keep.append(columns)
        base, raw, cells, first, size, public, textva, text = map(_at, columns)
        slot.store, slot.base, slot.raw, slot.cells, slot.segs, slot.first, slot.size = side.store.handle, base, raw, cells, len(columns[0]), first, size
        slot.open, slot.textva, slot.text, slot.ntext, slot.known = public, textva, text, len(side.textva), len(side.store.starts)
    held = []

    def ask(n, paired):
        """每次分头算之前现要名额，算完就还：中间单线程的几段不白占着。"""
        if tell:
            tell(paired)
        while held:
            held.pop().__exit__(None, None, None)
        if n:
            held.append(parallel.spare(min(parallel.CORES, n)))
            return held[-1].__enter__()
        return 0
    handle = c_void_p(LIB.match_run(ctypes.addressof(given), modules, len(_MODULES), ASK(ask)))
    pairs = np.empty(len(old.store.vas), PAIRED)
    pairs = pairs[:LIB.match_pairs(handle, _at(pairs))]
    data = np.empty(LIB.match_data(handle, None), AGREED)
    LIB.match_data(handle, _at(data))
    LIB.match_free(handle)
    return pairs, data
