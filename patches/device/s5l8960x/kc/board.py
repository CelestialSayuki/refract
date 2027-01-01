"""16 起的底座是 tvOS 内核，没有 mini 2 的功放驱动（CS35L19），要从它自己的 12.5.8 内核搬；它的 AppleEmbeddedAudio 也比 J72 的多
几个只有功放用的函数，不能两份内核各搬一半。所以整套从它自己的内核搬，登记的地址（按 J72 写）在这里换成它的。

两份内核只差功放和触摸参数，别的驱动代码相同、只是位置不同：代码按驱动对齐，数据按两边同一条指令指向哪里对应。
"""
import bisect
import difflib
import re

import numpy as np

from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import kc
from patches.lib.epitaxy.classes.enums import Enum
from patches.lib.kernel.image import Kernel
from patches.lib.kernel.merged_kc import MergedKC

AMP = "com.apple.driver.AppleCS35L19Amp"
HIGH = 0xfffffff000000000
KERNEL = (0xfffffff007004000, 0xfffffff009000000)
# 只有功放用的两个函数（按机型自己的地址）：AppleARMFunctionIISActive 的 withName(provider, 名字) 和登记时钟变化回调
FUNCTIONS = {16: {0xfffffff007d63a60: 0xfffffff0065405c8, 0xfffffff007d63c24: 0xfffffff0065407bc},
             17: {0xfffffff007d63a60: 0xfffffff0064af5b8, 0xfffffff007d63c24: 0xfffffff0064af7a4}}


def _codes(path):
    kernel = Kernel(path)
    merged = MergedKC(kernel)
    stubs = {b: merged.stub_of(b) for b, i in kernel.kexts.items() if "ModuleIndex" in i}
    return kernel, {b: (s.code, np.frombuffer(merged.code(s)[:s.size & ~3], "<u4")) for b, s in stubs.items() if s and s.size}


def _targets(base, words):
    """{第几条指令: adrp + add/ldr 指向的地址}"""
    index = np.nonzero((words[:-1] & 0x9f000000) == 0x90000000)[0]
    first, second = words[index].astype(np.int64), words[index + 1].astype(np.int64)
    page = ((first >> 29 & 3 | (first >> 5 & 0x7ffff) << 2) ^ 1 << 20) - (1 << 20)
    add, load = (second & 0xffc00000) == 0x91000000, (second & 0x3b000000) == 0x39000000
    low = (second >> 10 & 0xfff) << np.where(add, 0, second >> 30 & 3)
    keep = (add | load & (second >> 26 & 1 == 0)) & (second >> 5 & 31 == first & 31)
    at = (base - HIGH + 4 * index.astype(np.int64) >> 12) + page << 12
    return dict(zip(index[keep].tolist(), (HIGH + a for a in (at + low)[keep].tolist())))


class Moved:
    """J72 内核里的地址 → 另一机型内核里的同一处；换不到就报错。"""

    def __init__(self, old, new):
        (self.old, before), (self.new, after) = _codes(old), _codes(new)
        self.code, pairs = [], {}
        for bundle in before.keys() & after.keys():
            (a, x), (b, y) = before[bundle], after[bundle]
            u, v = kc.mask_words(x), kc.mask_words(y)
            n = min(len(u), len(v))
            if (u[:n] == v[:n]).mean() > 0.9:                           # 没插代码：最多差末尾的填充和几个页内偏移
                blocks = [(0, 0, n)]
            else:
                blocks = difflib.SequenceMatcher(None, u.tolist(), v.tolist(), autojunk=False).get_matching_blocks()
            here, there = _targets(a, x), _targets(b, y)
            for i, j, size in blocks:
                if size < 8:                                            # 太短的可能是碰巧一样
                    continue
                self.code.append((a + 4 * i, a + 4 * (i + size), b + 4 * j - a - 4 * i))
                pairs.update((here[k], there[k - i + j]) for k in range(i, i + size) if k in here and k - i + j in there)
        self.code.sort()
        self.first = min(a for a, _ in before.values())
        self.end = max(a + 4 * len(x) for a, x in before.values())
        self.pairs, self.data = pairs, sorted(pairs.items())
        self.text = next(g["vm"] for g in self.old.segs if g["name"] == "__TEXT_EXEC")

    def __call__(self, address):
        if self.text <= address < self.first:                           # 内核本体的代码两边位置相同
            return address
        if address in self.pairs:
            return self.pairs[address]
        if self.first <= address < self.end:
            at = bisect.bisect_right(self.code, (address, float("inf"))) - 1
            if at >= 0 and address < self.code[at][1]:
                return address + self.code[at][2]
        else:
            at = bisect.bisect_right(self.data, (address, float("inf")))
            near = {b - a for a, b in self.data[max(at - 1, 0):at + 1]}
            if len(near) == 1:                                          # 前后最近的两处挪了同样多
                return address + near.pop()
        raise ValueError(f"{address:#x}：换不到另一机型的内核")


def moved(value, move, low, key=False):
    """整张表换过去。low 以上只可能是旧内核的地址；以下的和新内核重叠，只有当键的才是旧内核的。"""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return move(value) if (KERNEL[0] if key else low) <= value < KERNEL[1] else value
    if isinstance(value, str):                                          # 键里有写成 arg:0x…:1 的，没名字的类叫 plain@0x…；其余字符串是说明
        return re.sub("0xfffffff0[0-9a-f]{8}", lambda m: hex(moved(int(m[0], 16), move, low, True)), value) if key or "@0x" in value else value
    if isinstance(value, dict):
        return {moved(k, move, low, True): moved(v, move, low) for k, v in value.items()}
    if type(value) in (tuple, list, set, frozenset):
        return type(value)(moved(v, move, low, key) for v in value)
    if isinstance(value, Enum):                                         # 里面的地址省了高位
        full = lambda address: move(address | HIGH)
        return Enum(value.name, value.added, [full(a) for a in value.sites], {full(a): x for a, x in value.edits.items()},
                    [(full(a), *rest) for a, *rest in value.switches])
    return value


def words(table, move):
    """改写的指令里 adrp 是按所在位置编码的，指令和目标各挪各的，要重新编码。"""
    def again(at, word):
        if not isinstance(word, int) or word & 0x9f000000 != 0x90000000:
            return word
        return isa.adrp(move(at), move(isa.adr_target(word, at)), word & 31)
    return {at: (old, again(at, new)) for at, (old, new) in table.items()}


def with_amp(order):
    """功放驱动接在它继承的 AppleEmbeddedAudio 之后。"""
    at = order.index("com.apple.driver.AppleEmbeddedAudio") + 1
    return [*order[:at], AMP, *order[at:]]
