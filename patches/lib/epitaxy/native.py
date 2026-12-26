"""native.c 的编译与调用：序列对齐（等价于 difflib）、函数特征、批量相似度、保序对齐、投票。

动态库按源码内容哈希缓存在 ipsw/cache/derived/epitaxy/，源码一改就重编。
"""
import ctypes
import hashlib
import os
import subprocess
from collections import namedtuple
from ctypes import POINTER, byref, c_double, c_int, c_int64, c_uint8, c_uint32, c_uint64, c_void_p
from pathlib import Path

import numpy as np

from patches.lib import parallel

SOURCE = Path(__file__).with_name("native.c")
CACHE = Path(__file__).resolve().parents[3] / "ipsw/cache/derived/epitaxy"
FLAGS = ["-O3", "-shared", "-fPIC", "-pthread"]

Match = namedtuple("Match", "a b size")
VOTE = np.dtype([("x", "<u8"), ("y", "<u8"), ("kind", "<i8")])
ALIGNED = np.dtype([("i", "<i8"), ("j", "<i8"), ("sim", "<f8"), ("margin", "<f8")])
USE = np.dtype([("target", "<u8"), ("at", "<u4"), ("kind", "u1"), ("_", "V3")])


class _Row(ctypes.Structure):
    _fields_ = [("va", c_uint64), ("n", c_uint32), ("uses", c_uint32), ("shape", c_void_p), ("sorted", c_void_p), ("use", c_void_p), ("cold", c_uint8)]


def _load():
    digest = hashlib.sha1(SOURCE.read_bytes() + " ".join(FLAGS).encode()).hexdigest()[:16]
    path = CACHE / f"native-{digest}.so"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(f".{os.getpid()}")                     # 几个进程同时编译时各写各的，改名是原子的
        subprocess.run(["cc", *FLAGS, str(SOURCE), "-o", str(fresh), "-lm"], check=True)
        fresh.replace(path)
    lib = ctypes.CDLL(str(path))
    p, n = c_void_p, c_int64
    for name, result, args in (
            ("blocks", n, [p, n, p, n, n, p]), ("sweep", n, [p, n, p, p]), ("tokens", None, [p, n, p]),
            ("store_new", p, [p, p, p, p, n]), ("store_free", None, [p]), ("store_add", n, [p, p, p, n, c_int]),
            ("store_uses", n, [p, n, p, p, p, c_int]), ("store_info", None, [p, n, p, p]), ("store_shapes", None, [p, n, p]), ("store_row", POINTER(_Row), [p, n]),
            ("constants_differ", c_int, [p, n, p, n, n]), ("score", c_double, [p, p, n, n]), ("scores", None, [p, p, p, p, n, c_double, p, c_int]),
            ("align", None, [p, p, p, p, p, p, n, c_double, p, p, c_int]), ("votes", n, [p, p, p, p, n, p, POINTER(p), c_int]),
            ("release", None, [p])):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, args
    return lib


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

    def shape(self, row):
        r = LIB.store_row(self.handle, row).contents
        return np.frombuffer(ctypes.string_at(r.shape, 4 * r.n), np.uint32) if r.n else np.empty(0, np.uint32)

    def shape_keys(self):
        """starts 里每个函数的骨架，按字节串给出。"""
        stops = np.cumsum(self.sizes[:len(self.starts)] * 4, dtype=np.int64)
        raw = np.empty(int(stops[-1]) if len(stops) else 0, np.uint8)
        LIB.store_shapes(self.handle, len(self.starts), _at(raw))
        raw, stops = raw.tobytes(), stops.tolist()
        return [raw[i:j] for i, j in zip([0, *stops], stops)]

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


def constants_differ(a, i, b, j, most):
    return bool(LIB.constants_differ(a.handle, i, b.handle, j, most))


def scores(a, b, x, y, floor=0):
    """a 的行 x[i] 与 b 的行 y[i] 的相似度，多线程。到不了 floor 的只给一个低于 floor 的上界。"""
    x, y, out = np.ascontiguousarray(x, np.int64), np.ascontiguousarray(y, np.int64), np.empty(len(x))
    with spare(len(x) // 4) as threads:
        LIB.scores(a.handle, b.handle, _at(x), _at(y), len(x), floor, _at(out), threads)
    return out


def votes(a, b, pairs):
    """每对函数对齐后同一位置的调用目标/数据引用：[[(旧地址, 新地址, 种类 1 调用/2 数据)]]，与 pairs 一一对应。"""
    pair = np.array(pairs, np.int64).reshape(-1, 2).T.copy()
    counts, out = np.empty(pair.shape[1], np.int64), c_void_p()
    with spare(len(counts)) as threads:
        n = LIB.votes(a.handle, b.handle, _at(pair[0]), _at(pair[1]), len(counts), _at(counts), byref(out), threads)
    rows = np.frombuffer(ctypes.string_at(out, n * VOTE.itemsize), VOTE)
    LIB.release(out)
    rows, stops = list(zip(rows["x"].tolist(), rows["y"].tolist(), rows["kind"].tolist())), np.cumsum(counts).tolist()
    return [rows[i:j] for i, j in zip([0, *stops], stops)]


def align(a, b, gaps, floor):
    """gaps = [(左侧行号, 右侧行号)]。每个空隙返回 [(左下标, 右下标, 相似度, 与次优的差)]；相似度低于 floor 的不配。"""
    side = [[g[k] for g in gaps] for k in (0, 1)]
    flat = [np.array([r for rows in s for r in rows], np.int64) for s in side]
    offset = [np.cumsum([0, *map(len, s)], dtype=np.int64) for s in side]
    out, counts = np.empty(len(flat[0]), ALIGNED), np.empty(len(gaps), np.int64)
    with spare(len(flat[0]) // 2) as threads:
        LIB.align(a.handle, b.handle, _at(flat[0]), _at(offset[0]), _at(flat[1]), _at(offset[1]), len(gaps), floor, _at(out), _at(counts), threads)
    return [out[at:at + n].tolist() for at, n in zip(offset[0].tolist(), counts.tolist())]
