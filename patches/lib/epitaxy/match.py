"""两个内核之间的函数、全局数据对应：不靠符号，也不靠手工表。

证据按强弱依次使用，前一步的结果是后一步的锚点：
  1. 锚点   同名模块里骨架唯一相同的函数；引用的字符串集合唯一相同的函数
  2. 传播   已配对的两个函数按指令骨架对齐，同一位置的 bl/b 目标互投一票，同一位置 adrp 取的数据地址也互投一票；
            配上的数据地址若是函数指针表（虚表、回调表），两张表再对齐，逐项投票
  3. 顺序   同一模块的函数按源码顺序排列；两个锚点之间的空隙做保序对齐
  4. 相邻   前后邻居都已配对成相邻的函数
  5. 收尾   前四步不再增加后：两个锚点之间两边剩下的函数一样多，按位置一一对应（夹住）；同一模块里互为最相似、且比第二名
            明显高（互为最佳）。随机藏掉已配对的函数重推，两者的错误率都在千分之二左右
否决（第 5 步不用；位置证据 3、4 最容易把一排长得一样的小函数错开一格，靠它们纠正）：
  - 旧内核里被别的模块调用的函数，对应的必须是新内核里可被外部引用的函数
  - 短函数的立即常量必须相同（事件码、下标就是它们的全部区别）
  - 引用的全局数据必须和别处已经定下的数据对应一致（同形的构造函数只差虚表地址）
2–4 交替到不再增加，再用全部数据对应复查一遍，撤掉矛盾的并禁止再配，重来。每条结果带票数、第二名票数和骨架相似度，低于门槛的不给结论。

输入是 Image：{模块名: [(基址, 字节)]} 加几个取数函数，和具体内核格式无关。
全部步骤都在 native.c 里（向量化 + 多线程），这里只准备输入；裁决的先后会影响结果，所以保持单线程、顺序固定（同一批按地址从低到高）。
"""
import bisect
import re
from collections import defaultdict
from functools import cached_property

import numpy as np

from patches.lib.epitaxy import native

RET = 0xd65f03c0
VERSION = re.compile(rb"-\d+(\.\d+)+|/BuildRoot|@/.*/|:\d+$")


class Image:
    """一个内核的只读视图。

    modules  {模块名: [(基址, bytes)]}，内核本体也是一个模块
    data     [(基址, bytes)]：非代码段，用来找指向代码的指针（虚表、回调）和字符串
    resolve  把桩函数地址换成真正目标，不是桩返回 None
    pointer  把 8 字节原始值换成地址（带标签/链式指针），不是指针返回 None 或不在代码里的值
    """

    def __init__(self, modules, data, resolve=lambda va: None, starts=()):
        self.modules, self.resolve = modules, resolve
        self.data = sorted(data)
        self._bases = [b for b, _ in self.data]
        self.chunks = sorted((base, base + len(raw) // 4 * 4, name) for name, code in modules.items() for base, raw in code)
        self._lows = [c[0] for c in self.chunks]
        self.words = {base: np.frombuffer(raw[:len(raw) // 4 * 4], "<u4") for code in modules.values() for base, raw in code}
        self._find_functions(starts)
        self._table_memo = {}

    def owner(self, va):
        i = bisect.bisect_right(self._lows, va) - 1
        return self.chunks[i][2] if i >= 0 and va < self.chunks[i][1] else None

    def _owner_index(self, va):
        """地址数组 → 所在代码块下标，不在代码里为 -1。"""
        i = np.searchsorted(np.array(self._lows, np.uint64), va, side="right") - 1
        return np.where((i >= 0) & (va < np.array([c[1] for c in self.chunks], np.uint64)[i]), i, -1)

    def resolve_all(self, targets):
        """目标地址数组，桩换成真正目标。"""
        unique = distinct(targets)
        return np.array([self.resolve(va) or va for va in unique.tolist()], np.uint64)[np.searchsorted(unique, targets)] if len(unique) else targets

    def _find_functions(self, extra):
        """顺带记下被别的模块直接调用（经桩也算）的函数，加上给定的导出符号 = public。"""
        found = [np.array([va for va in extra if self.owner(va)], np.uint64)]
        self.public = set(extra)
        for number, (base, _, _) in enumerate(self.chunks):
            w = self.words[base]
            index = np.nonzero((w >> 26) == 0x25)[0]
            offset = (w[index] & 0x3ffffff).astype(np.int64)
            offset -= (offset >> 25) << 26
            targets = self.resolve_all(distinct(np.uint64(base) + (4 * (index + offset)).astype(np.uint64)))
            owner = self._owner_index(targets)
            found.append(targets[owner >= 0])
            names = np.array([c[2] == self.chunks[number][2] for c in self.chunks] + [False])
            self.public.update(targets[~names[owner]].tolist())
        calls = len(found)                                             # 数据里像指针的值可能碰巧落在函数中间：没人直接调用的，前一条得是函数结尾才算起点
        for _, raw in self.data:
            value = np.frombuffer(raw[:len(raw) // 8 * 8], "<u8")
            va = _code_pointer(value)
            found.append(distinct(va[(value != 0) & ((va & np.uint64(3)) == 0) & (self._owner_index(va) >= 0)]))
        called = distinct(np.concatenate(found[:calls]))
        found = distinct(np.concatenate(found))
        self.functions, self.end = defaultdict(list), {}
        for base, end, name in self.chunks:
            inside = found[np.searchsorted(found, np.uint64(base)):np.searchsorted(found, np.uint64(end))]
            at = ((inside - np.uint64(base)) // np.uint64(4)).astype(np.int64)
            inside = inside[_among(inside, called) | (at == 0) | _ends(self.words[base][at - 1]) | _prologue(self.words[base][at])]
            spans = native.sweep(self.words[base], distinct((inside - np.uint64(base)) // np.uint64(4)))
            if len(spans):
                start, stop = (base + 4 * spans.T.astype(object)).tolist()
                self.functions[name] += start
                self.end.update(zip(start, stop))

    @cached_property
    def features(self):
        return native.Store(self)

    def body(self, va, limit=1500):
        i = bisect.bisect_right(self._lows, va) - 1
        base = self.chunks[i][0]
        return self.words[base][(va - base) // 4:(min(self.end.get(va, va + 4), va + 4 * limit) - base) // 4]

    def read(self, va, size):
        i = bisect.bisect_right(self._bases, va) - 1
        if i < 0 or va >= self._bases[i] + len(self.data[i][1]):
            return b""
        return self.data[i][1][va - self._bases[i]:va - self._bases[i] + size]

    @cached_property
    def _runs(self):
        """每个数据段：逐个 8 字节解成代码指针，以及从每一格起连续有几个。"""
        out = []
        for _, raw in self.data:
            value = np.frombuffer(raw[:len(raw) // 8 * 8], "<u8")
            va = _code_pointer(value)
            bad = np.append(np.nonzero((value == 0) | (self._owner_index(va) < 0))[0], len(value))
            at = np.arange(len(value))
            out.append((va, bad[np.searchsorted(bad, at)] - at))
        return out

    def table(self, va, limit=700):
        """va 起连续的代码指针。"""
        i = bisect.bisect_right(self._bases, va) - 1
        if va % 8 or i < 0 or va + 8 > self._bases[i] + len(self.data[i][1]):
            return _EMPTY
        (values, runs), at = self._runs[i], (va - self._bases[i]) // 8
        return values[at:at + min(limit, int(runs[at]))]

    def is_table(self, va):
        """va 起至少连着 4 个代码指针。"""
        if va not in self._table_memo:
            self._table_memo[va] = len(self.table(va)) >= 4
        return self._table_memo[va]

_EMPTY = np.empty(0, np.uint64)


def distinct(values):
    """排好序、去掉重复的（np.unique 对整数先走哈希，慢好几倍）。"""
    values = np.sort(values)
    return values[np.append(True, values[1:] != values[:-1])] if len(values) else values


def _among(values, sorted_set):
    """逐个判断在不在排好序的 sorted_set 里。"""
    if not len(sorted_set):
        return np.zeros(len(values), bool)
    return sorted_set[np.minimum(np.searchsorted(sorted_set, values), len(sorted_set) - 1)] == values


def _ends(w):
    """指令数组里哪些能是函数的最后一条：ret/br、b、brk，或函数之间的填充。"""
    return ((w & 0xfffffc1f) == RET & 0xfffffc1f) | ((w & 0xfffffc1f) == 0xd61f0000) | ((w >> 26) == 5) | ((w & 0xffe0001f) == 0xd4200000) | (w == 0) | (w == 0xd503201f)


def _prologue(w):
    """stp …,[sp,#-n]! 或 sub sp,sp,#n。"""
    return ((w & 0xffc003e0) == 0xa98003e0) | ((w & 0xff8003ff) == 0xd10003ff)


def _code_pointer(value):
    return value & np.uint64(0xfffffffff) | np.uint64(0xfffffff000000000)


def tokens(w):
    """指令骨架：去掉寄存器、地址和结构偏移，保留操作码与立即常量（nop 不算）。两版编译器的寄存器分配和字段偏移不同，这些不算差异。"""
    return native.tokens(w)[w != 0xd503201f]


WHY = ("", "骨架唯一相同", "字符串集合唯一相同", "调用位置 {votes} 票/次名 {second}，骨架 {sim:.2f}", "源码顺序，骨架 {sim:.2f}",
       "相邻，骨架 {sim:.2f}", "相邻（两侧），骨架 {sim:.2f}", "夹住，骨架 {sim:.2f}", "互为最佳，骨架 {sim:.2f}")


class Matcher:
    """run() 之后：pairs {旧函数: 新函数}，按配上的先后；data() 全局数据对应；evidence(旧函数) 依据。"""

    def __init__(self, old, new, modules=None):
        self.old, self.new = old, new
        self.modules = [m for m in (modules or old.functions) if m in old.functions and m in new.functions]

    def run(self, tell=None):
        found, self._data = native.match(*(self._side(image) for image in (self.old, self.new)), len(self.modules), tell)
        self.pairs = dict(zip(found["a"].tolist(), found["b"].tolist()))
        self._why = dict(zip(self.pairs, found))
        return self

    def data(self):
        """全局数据对应 {旧地址: (新地址, 票数, 次名票数)}，只给一边倒的。"""
        return {x: (y, n, second) for x, y, n, second in self._data.tolist()}

    def evidence(self, a):
        row = self._why[a]
        return WHY[row["why"]].format(votes=row["votes"], second=row["second"], sim=row["sim"])

    def score(self, a, b):
        x, y = self.old.features, self.new.features
        return native.score(x, x.row(a), y, y.row(b))

    def _side(self, image):
        """native.match 要的一边：特征、各共有模块的函数从第几行起有几个、每行能不能被别的模块引用、数据段、字符串。"""
        store = image.features
        targets = distinct(np.concatenate([_EMPTY, *(va[runs > 0] for va, runs in image._runs), store.uses[0][store.uses[1] == 1]]))
        while len(targets):                                            # 指针表和调用指到的、不是已知函数开头的地址也要有一行
            targets = targets[(image._owner_index(targets) >= 0) & ~_among(targets, np.sort(store.vas))]
            if len(targets):
                target, kind, _ = store.add(targets.tolist())
                targets = distinct(target[kind == 1])
        first, at = {}, 0
        for name, found in image.functions.items():
            first[name] = at
            at += len(found)
        public = np.sort(np.fromiter(image.public, np.uint64, len(image.public)))
        address = distinct(store.uses[0][store.uses[1] == 2])
        text = native.texts(image.data, address)
        for i in np.nonzero(text["length"] == -2)[0].tolist():         # 带版本号、构建路径的：抹掉再比
            text[i] = native.text_key(VERSION.sub(b"", image.read(int(address[i]), int(text[i]["hi"]))))
        return native.Side(store, image.data, np.array([first[m] for m in self.modules], np.int64), np.array([len(image.functions[m]) for m in self.modules], np.int64),
                           _among(store.vas, public), address, text)
