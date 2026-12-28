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
2–4 交替到不再增加，再用全部数据对应复查一遍，撤掉矛盾的并禁止再配，重来。每条结果带票数、第二名票数和骨架相似度，低于门槛的不给结论，由 rejected 列出。

输入是 Image：{模块名: [(基址, 字节)]} 加几个取数函数，和具体内核格式无关。
逐指令、逐对的计算都在 native.c 里（向量化 + 多线程），这里只剩投票和裁决；裁决的先后会影响结果，所以保持单线程、顺序固定。
"""
import bisect
import itertools
import re
from collections import defaultdict
from functools import cached_property
from operator import itemgetter

import numpy as np

from patches.lib import parallel
from patches.lib.epitaxy import native

RET = 0xd65f03c0
MIN_SIMILARITY = 0.55
SQUEEZE = 8                                             # 夹住：空隙最多这么多个函数
SHORT = 14                                              # 不超过这么多条指令算短函数
TEXT = re.compile(rb"[\t\n\x20-\x7e]{4,}")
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
        self._string_memo, self._table_memo = {}, {}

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

    @cached_property
    def pointers(self):
        """(数据段里出现过的全部代码指针, [每个数据段逐格的指针编号])；不是指针的格子编号无意义。"""
        targets = distinct(np.concatenate([_EMPTY, *(va[runs > 0] for va, runs in self._runs)]))
        return targets, [np.searchsorted(targets, va) for va, _ in self._runs]

    def table(self, va, limit=700, numbers=False):
        """va 起连续的代码指针；numbers：给 pointers 里的编号。"""
        i = bisect.bisect_right(self._bases, va) - 1
        if va % 8 or i < 0 or va + 8 > self._bases[i] + len(self.data[i][1]):
            return _EMPTY
        (values, runs), at = self._runs[i], (va - self._bases[i]) // 8
        return (self.pointers[1][i] if numbers else values)[at:at + min(limit, int(runs[at]))]

    def is_table(self, va):
        """va 起至少连着 4 个代码指针。"""
        if va not in self._table_memo:
            self._table_memo[va] = len(self.table(va)) >= 4
        return self._table_memo[va]

    def string(self, va):
        if va not in self._string_memo:
            text = self.read(va, 400).split(b"\0")[0]
            self._string_memo[va] = text if TEXT.fullmatch(text) else None
        return self._string_memo[va]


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


def _top(counter, n):
    """票数最高的 n 项，同票按先后。"""
    items = list(counter.items())
    return items if len(items) == 1 else sorted(items, key=itemgetter(1), reverse=True)[:n]


class Matcher:
    def __init__(self, old, new, modules=None, progress=lambda text: None):
        self.old, self.new, self.progress = old, new, progress
        self.modules = [m for m in (modules or old.functions) if m in old.functions and m in new.functions]
        self.pairs, self.reverse, self.evidence = {}, {}, {}
        self.votes, self.data_votes = defaultdict(dict), defaultdict(dict)
        self._sim, self._tables, self.queue = {}, set(), []
        self._listed, self._looked = [], 0
        self._a, self._b = old.features, new.features
        targets = old.pointers[0]                                      # 表里每个指针现在配给谁（低 32 位，一个内核不到 4GB；1 = 没配）
        self._number, self._paired, self._aligned = dict(zip(targets.tolist(), range(len(targets)))), np.ones(len(targets), np.uint32), {}
        self._changes, self._seen = defaultdict(int), {}               # 模块 → 配对改动次数；(步骤, 模块) → 上次处理时的次数
        self.banned = set()

    def score(self, a, b):
        sim = self._sim.get((a, b))
        if sim is None:
            sim = self._sim[a, b] = native.score(self._a, self._a.row(a), self._b, self._b.row(b))
        return sim

    def accept(self, a, b, why, sure=False):
        """sure：证据本身已经唯一，不再看是否公开、常量是否相同。"""
        if a in self.pairs or b in self.reverse or (a, b) in self.banned:
            return False
        if not sure and (a in self.old.public and b not in self.new.public or self._constants_differ(a, b)):
            return False
        self.pairs[a], self.reverse[b], self.evidence[a] = b, a, why
        if a in self._number:
            self._paired[self._number[a]] = b & 0xffffffff
        self.queue.append(a)
        self._changes[self.old.owner(a)] += 1
        return True

    def _idle(self, step, module):
        """这个模块的配对从上次跑这一步之前到现在没动过：再跑一遍结果相同，跳过。"""
        now = self._changes[module]
        same = self._seen.get((step, module)) == now
        self._seen[step, module] = now
        return same

    def _drop(self, a):
        b = self.pairs.pop(a)
        del self.reverse[b], self.evidence[a]
        self.banned.add((a, b))
        if a in self._number:
            self._paired[self._number[a]] = 1
        self._changes[self.old.owner(a)] += 1

    def _constants_differ(self, a, b):
        return native.constants_differ(self._a, self._a.row(a), self._b, self._b.row(b), SHORT)

    def _refute(self):
        """位置证据配的对里，数据引用和别处的定论矛盾的撤掉。返回撤掉的个数。"""
        known, wrong = {}, []
        for a, why in self.evidence.items():
            if not why.startswith(("源码顺序", "相邻", "调用位置")):
                continue
            size, uses = self._a.size(self._a.row(a)), self._a.refs(self._a.row(a))
            if size > SHORT or not uses:
                continue
            row = self._b.row(self.pairs[a])
            if self._b.size(row) != size:
                continue
            refs = dict(self._b.refs(row))
            for i, x in uses:
                y = refs.get(i)
                if x not in known:
                    known[x] = self._agreed(x)
                sure = known[x]
                if y and sure and sure[1] >= 2 and sure[0] != y:
                    wrong.append(a)
                    break
        for a in wrong:
            self._drop(a)
        return len(wrong)

    # 1. 锚点
    def anchor(self):
        for image in (self.old, self.new):
            image.features                                             # 先算好让子进程继承
        task = parallel.Task()
        process = task.start(lambda: self._string_keys(self.old))
        shapes = [self._shape_keys(image) for image in (self.old, self.new)]
        strings = [self._string_keys(self.new)]
        strings.insert(0, task.result())
        process.join()
        for module in self.modules:
            for keys, why in ((shapes, "骨架唯一相同"), (strings, "字符串集合唯一相同")):
                sides = []
                for side, image in enumerate((self.old, self.new)):
                    table = defaultdict(list)
                    for va in image.functions[module]:
                        key = keys[side].get(va)
                        if key:
                            table[key].append(va)
                    sides.append(table)
                for key, a in sides[0].items():
                    b = sides[1].get(key, ())
                    if len(a) == len(b) == 1 and (keys is shapes or self.score(a[0], b[0]) >= 0.4):
                        self.accept(a[0], b[0], why)

    @staticmethod
    def _shape_keys(image):
        return {va: key for va, key in zip(image.features.starts.tolist(), image.features.shape_keys()) if len(key) >= 32}

    @staticmethod
    def _string_keys(image):
        """新编译器把 panic 等不返回的路径拆成单独的冷块：它们的字符串算在调用者头上，自己不参加配对。"""
        store = image.features
        target, kind, row = store.uses
        cold, count = store.cold.astype(bool), len(store.starts)
        address, back = np.unique(target[kind == 2], return_inverse=True)
        text = [text and VERSION.sub(b"", text) for text in map(image.string, address.tolist())]
        some = np.array([t is not None for t in text], bool)[back]
        own = defaultdict(set)
        for r, i in zip(row[kind == 2][some].tolist(), back[some].tolist()):
            own[r].add(text[i])
        found = {r: set(texts) for r, texts in own.items() if not cold[r]}
        for r, va in zip(row[kind == 1].tolist(), target[kind == 1].tolist()):
            callee = store.rows.get(va)
            if callee in own and callee < count and cold[callee] and not cold[r]:
                found.setdefault(r, set()).update(own[callee])
        return {va: frozenset(found[r]) for r, va in enumerate(store.starts.tolist()) if r in found and sum(map(len, found[r])) >= 12}

    # 2. 传播
    def propagate(self):
        while self.queue:
            wave = [(a, self.pairs[a]) for a in self.queue if a in self.pairs]                # 排队期间可能被 _evict 撤掉
            self.queue, touched = [], set()
            for found in native.votes(self._a, self._b, [(self._a.row(a), self._b.row(b)) for a, b in wave]):
                if found:
                    touched |= self._count(found)
            for x in touched:
                self._decide(x)

    def _count(self, found):
        touched = set()
        for x, y, kind in found:
            votes = (self.votes if kind == 1 else self.data_votes)[x]
            votes[y] = n = votes.get(y, 0) + 1
            if kind == 1:
                touched.add(x)
            elif n == 1 and self.old.is_table(x):
                touched |= self._vote_table(x, y)
        return touched

    def _vote_table(self, x, y):
        """两个数据地址都是函数指针表时按序对齐：已配对的项当锚点，等长空隙逐项投票。"""
        touched = set()
        if not self.old.is_table(x) or not self.new.is_table(y) or (x, y) in self._tables:
            return touched
        self._tables.add((x, y))
        known = self._paired[self.old.table(x, numbers=True)]
        state = known.tobytes()
        before, hits = self._aligned.get((x, y), (None, None))
        if state != before:                                            # 表里各项的配对没变过，对齐结果就不变
            hits = list(self._align_table(x, y, known))
            self._aligned[x, y] = state, hits
        for p, q in hits:
            self.votes[p][q] = self.votes[p].get(q, 0) + 2
            touched.add(p)
        return touched

    def _align_table(self, x, y, known):
        a, b = self.old.table(x).tolist(), self.new.table(y)
        b32, b = b.astype(np.uint32), b.tolist()
        for tag, i1, i2, j1, j2 in native.opcodes(native.matching_blocks(known, b32), len(a), len(b)):
            if tag == "replace" and i2 - i1 == j2 - j1:
                for p, q in zip(a[i1:i2], b[j1:j2]):
                    if p not in self.pairs and self._same_module(p, q) and self.score(p, q) >= MIN_SIMILARITY:
                        yield p, q

    def _same_module(self, x, y):
        a, b = self.old.owner(x), self.new.owner(y)
        return a and a == b

    def _decide(self, x):
        if x in self.pairs or not self.votes[x]:
            return
        self._evict(x)
        ranked = [(y, n) for y, n in _top(self.votes[x], 6)
                  if y not in self.reverse and (x not in self.old.public or y in self.new.public)]
        if not ranked:
            return
        (y, n), second = ranked[0], ranked[1][1] if len(ranked) > 1 else 0
        sim = self.score(x, y)
        if n >= 2 * second and (sim >= MIN_SIMILARITY or n >= 6 and n >= 5 * second) and (n >= 2 or sim >= 0.7):
            self.accept(x, y, f"调用位置 {n} 票/次名 {second}，骨架 {sim:.2f}")

    def _evict(self, x):
        """x 几乎一致地指向 y，而 y 已被只有零星证据的别人占住：撤掉占位的。"""
        (y, n), (_, second) = [*_top(self.votes[x], 2), (0, 0)][:2]
        holder = self.reverse.get(y)
        if holder is None or n < 20 or n < 5 * second or n < 5 * self.votes[holder].get(y, 0) or self.score(holder, y) >= 0.9:
            return
        self._drop(holder)

    # 3. 顺序
    def fill(self, window=250):
        """空隙之间互不影响，先收齐再一起对齐。"""
        gaps, added = [gap for gap in self._gaps("fill") if max(map(len, gap)) <= window], 0
        rows = [([self._a.row(x) for x in left], [self._b.row(y) for y in right]) for left, right in gaps]
        for (left, right), found in zip(gaps, native.align(self._a, self._b, rows, MIN_SIMILARITY)):
            whole = len(found) == len(left) == len(right)
            for i, j, sim, margin in found:
                if sim >= 0.75 and (margin >= 0.1 or whole):
                    added += self.accept(left[i], right[j], f"源码顺序，骨架 {sim:.2f}")
        return added

    def _gaps(self, step):
        """相邻两个锚点之间，两边还没配对的函数。"""
        for module in self.modules:
            if self._idle(step, module):
                continue
            a, b = self.old.functions[module], self.new.functions[module]
            where = {va: i for i, va in enumerate(b)}
            chain = _increasing([(i, where[self.pairs[va]]) for i, va in enumerate(a) if self.pairs.get(va) in where])
            for (i0, j0), (i1, j1) in zip([(-1, -1)] + chain, chain + [(len(a), len(b))]):
                if i1 - i0 == 1 or j1 - j0 == 1:
                    continue
                left = [va for va in a[i0 + 1:i1] if va not in self.pairs]
                right = [va for va in b[j0 + 1:j1] if va not in self.reverse]
                if left and right:
                    yield left, right

    # 4. 相邻
    def grow(self):
        added = 0
        for module in self.modules:
            if self._idle("grow", module):
                continue
            a, b = self.old.functions[module], self.new.functions[module]
            where = {va: i for i, va in enumerate(b)}
            for step in (1, -1):
                order = range(len(a)) if step == 1 else range(len(a) - 1, -1, -1)
                for i in order:
                    k = i - step
                    if a[i] in self.pairs or not 0 <= k < len(a) or self.pairs.get(a[k]) not in where:
                        continue
                    j = where[self.pairs[a[k]]] + step
                    if not 0 <= j < len(b) or b[j] in self.reverse:
                        continue
                    n, m = i + step, j + step
                    both = 0 <= n < len(a) and 0 <= m < len(b) and self.pairs.get(a[n]) == b[m]
                    sim = self.score(a[i], b[j])
                    if both and sim >= 0.5 or sim >= 0.8 and self._a.size(self._a.row(a[i])) >= 6:
                        added += self.accept(a[i], b[j], f"相邻{'（两侧）' if both else ''}，骨架 {sim:.2f}")
        return added

    # 5. 收尾
    def squeeze(self):
        added = 0
        for left, right in list(self._gaps("squeeze")):
            if len(left) == len(right) <= SQUEEZE:
                sims = [self.score(x, y) for x, y in zip(left, right)]
                if min(sims) >= (0.3 if len(left) <= 2 else 0.5):
                    added += sum(self.accept(x, y, f"夹住，骨架 {sim:.2f}", True) for x, y, sim in zip(left, right, sims))
        return added

    def mutual(self, least=20, floor=0.7, margin=0.1):
        added = 0
        for module in self.modules:
            if self._idle("mutual", module):
                continue
            (a, size_a), (b, size_b) = (self._free(image, module, taken, least) for image, taken in ((self.old, self.pairs), (self.new, self.reverse)))
            if not len(a) or not len(b):
                continue
            low, high = np.searchsorted(size_b, size_a * 0.7), np.searchsorted(size_b, size_a / 0.7, side="right")
            count = high - low
            x = np.repeat(np.arange(len(a)), count)
            y = np.arange(len(x)) - np.repeat(np.cumsum(count) - count, count) + np.repeat(low, count)
            sims = native.scores(self._a, self._b, a[x], b[y], floor - margin)
            keep = sims >= floor - margin
            x, y, sims = x[keep], y[keep], sims[keep]
            best_x, best_y = (_best(k, sims, n) for k, n in ((x, len(a)), (y, len(b))))
            good = (sims >= floor) & (sims - np.maximum(*(np.where(sims == top[k], second[k], 1) for k, (top, second) in ((x, best_x), (y, best_y)))) >= margin)
            for i, j, sim in zip(a[x[good]].tolist(), b[y[good]].tolist(), sims[good].tolist()):
                added += self.accept(self._a.va(i), self._b.va(j), f"互为最佳，骨架 {sim:.2f}", True)
        return added

    @staticmethod
    def _free(image, module, taken, least):
        """模块里还没配对、不太短的函数：(行号, 大小)，按大小排。"""
        rows = np.array([image.features.row(va) for va in image.functions[module] if va not in taken], np.int64)
        size = image.features.sizes[rows].astype(np.int64)
        order = np.argsort(size, kind="stable")
        order = order[size[order] >= least]
        return rows[order], size[order]

    def run(self):
        self.anchor()
        self.progress(f"锚点 {len(self.pairs)}")
        last = iter([self.mutual])                                     # 最慢的一步，只跑一次
        while True:
            self.propagate()
            self._tables.clear()                                       # 锚点变多了，表重对一遍
            for x in set().union(*[self._vote_table(x, found[0]) for x in self._data_tables() if (found := self._agreed(x))]):
                self._decide(x)
            self.propagate()
            self.progress(f"传播后 {len(self.pairs)}")
            if not self.fill() + self.grow():
                wrong = self._refute()
                self.progress(f"复查撤掉 {wrong}")
                if (not wrong or not self.fill() + self.grow()) and not (self.squeeze() or next(last, int)()):
                    break
        return self

    def data(self):
        """全局数据对应 {旧地址: (新地址, 票数, 次名票数)}，只给一边倒的。"""
        return {x: found for x in self.data_votes if (found := self._agreed(x))}

    def _agreed(self, x):
        counter = self.data_votes.get(x)
        if not counter:
            return None
        (y, n), (_, second) = [*_top(counter, 2), (0, 0)][:2]
        return (y, n, second) if n >= 3 * second else None

    def _data_tables(self):
        """有票的数据地址里是函数指针表的，按头一次得票的先后。"""
        self._listed += [x for x in itertools.islice(self.data_votes, self._looked, None) if self.old.is_table(x)]
        self._looked = len(self.data_votes)
        return self._listed

    def rejected(self, x):
        """没给结论的地址：票面与相似度，供人看。"""
        return [(y, n, round(self.score(x, y), 2)) for y, n in _top(self.votes[x], 4)]


def _best(key, value, n):
    """按 key 分组的最大值与次大值（没有为 0）。"""
    top, second = np.zeros(n), np.zeros(n)
    order = np.lexsort((-value, key))
    k, v = key[order], value[order]
    first = np.nonzero(np.r_[True, k[1:] != k[:-1]])[0] if len(k) else np.empty(0, np.int64)
    top[k[first]] = v[first]
    after = first + 1
    after = after[(after < len(k))]
    after = after[k[after] == k[after - 1]]
    second[k[after]] = v[after]
    return top, second


def _increasing(points):
    """最长严格递增子序列（按第二个坐标）。"""
    tails, index, back = [], [], {}
    for k, (_, j) in enumerate(points):
        at = bisect.bisect_left(tails, j)
        tails[at:at + 1], index[at:at + 1] = [j], [k]
        back[k] = index[at - 1] if at else None
    out, k = [], index[-1] if index else None
    while k is not None:
        out.append(points[k])
        k = back[k]
    return out[::-1]
