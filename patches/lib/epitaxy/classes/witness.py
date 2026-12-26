"""同版本原生对照：要搬的 kext 在另一份同版本内核（PORT.NATIVE，比如 iPad 的 17 对 tvOS 17）里有苹果自己编的版本时，旧代码和它逐条对齐，
直接读出每条虚调用的新槽号；它引用的外部地址，再经"原生 → 新内核"的全内核匹配（同版本，几乎逐个对得上）换成新内核的。基类（系统自带的）两份内核编号相同，照用；接收者是搬过来的类、槽又是它自己加的，原生那份可能多插了几个，
所以只拿来认接收者是哪个候选类，槽号仍按搬过来的类算。
"""
import json
from collections import Counter
from functools import lru_cache

import numpy as np

from patches.lib.epitaxy.classes import harvest, port
from patches.lib.epitaxy.classes.images import K12, K13

PORT = port.current()
STORE = harvest.OUT.with_name("native.json")


def _match(old, new):
    from patches.lib.epitaxy.match import Matcher
    done = Matcher(old, new).run()
    return done.pairs, {a: to for a, (to, votes, _) in done.data().items() if votes > 1}


def make():
    from patches.lib.parallel import Task
    native, task = harvest.view(K13(PORT.NATIVE)), Task()
    process = task.start(lambda: _match(native, harvest.view(K13())))
    pairs, _ = _match(harvest.view(K12(), PORT.NATIVE_AS), native)
    across, data = task.result()
    process.join()
    STORE.write_text(json.dumps(dict(pairs=pairs, across={**data, **across})))


class Witness:
    def __init__(self):
        self.kernel = K13(PORT.NATIVE)
        self.image = harvest.view(self.kernel)
        self.pairs, self.across = ({int(a): b for a, b in d.items()} for d in map(json.loads(STORE.read_text()).get, ("pairs", "across")))
        self._starts = {}

    @property
    def _places(self):
        """函数 → 数据段里指向它的地址。"""
        if not hasattr(self, "_where"):
            values, at = [], []
            for (base, _), (va, runs) in zip(self.image.data, self.image._runs):
                k = np.nonzero(runs)[0]
                values.append(va[k])
                at.append(np.uint64(base) + np.uint64(8) * k.astype(np.uint64))
            values, at = np.concatenate(values), np.concatenate(at)
            order = np.argsort(values, kind="stable")
            self._where = values[order], at[order]
        return self._where

    def places(self, function):
        values, at = self._places
        lo, hi = np.searchsorted(values, np.uint64(function), "left"), np.searchsorted(values, np.uint64(function), "right")
        return at[lo:hi].tolist()

    def _start(self, reg, name):
        """搬过来的类在原生内核里的虚表起点：它重写的基类虚函数按已知的新槽号倒推，九成以上都指着它、又没有并列的才算。"""
        if name not in self._starts:
            table, mapped, n = reg.vt12(name), reg.slot_map(name), self._inherited(reg, name)
            votes, asked = Counter(), 0
            for i, f in enumerate(table[1][:n] if table and mapped else ()):
                if i in mapped[0] and table[1].count(f) == 1 and f in self.pairs:
                    asked += 1
                    votes.update({at - 8 * mapped[0][i][0] for at in self.places(self.pairs[f])})
            (best, most), *rest = votes.most_common(2) or [(None, 0)]
            self._starts[name] = best if asked > 1 and most >= 0.9 * asked and (not rest or rest[0][1] < most) else None
        return self._starts[name]

    def _inherited(self, reg, name):
        base = next((c for c in reg.chain(name) if not reg.ported(c)), None)
        return (base and reg.n12(base)) or 0

    def slots(self, reg, name, s):
        """类 name 的旧槽 s 在原生内核里可能是几号：(最小, 最大)。"""
        inherited = self._inherited(reg, name)
        if s < inherited:
            mapped = reg.slot_map(name)
            return (mapped[0][s][0],) * 2 if mapped and s in mapped[0] else (0, 1 << 16)
        name = [c for c in reg.chain(name) if (reg.n12(c) or 0) > s][-1]                     # 最早有这个槽的祖先：子类跟它一样
        start, functions = self._start(reg, name), reg.vt12(name)[1]
        if start is None:
            return 0, 1 << 16
        theirs = self.image.table(start).tolist()

        def seen(i):
            g = self.pairs.get(functions[i])
            return theirs.index(g) if functions.count(functions[i]) == 1 and theirs.count(g) == 1 else None
        if (j := seen(s)) is not None:
            return j, j
        around = []                                     # 自己没配上：夹在前后最近的两个之间
        for step in (-1, 1):
            i = s + step
            while inherited <= i < len(functions) and seen(i) is None:
                i += step
            around.append(seen(i) - i if inherited <= i < len(functions) else None)
        low, high = around
        return s + (low or 0), s + high if high is not None else len(theirs) - 1

    def receiver_slot(self, reg, names, s, there):
        """原生代码取的是 there 号：候选类里哪些对得上，按它们算出的新槽号（对得上的说法不一，或有说不准又不一致的，返回 None）。"""
        fits, unsure = set(), set()
        for n in names:
            if (reg.n12(n) or 0) <= s or not (m := reg.slot_map(n)):
                continue
            if s in m[0]:
                low, high = self.slots(reg, n, s)
                (fits if low == high == there else unsure if low <= there <= high else set()).add(m[0][s][0])
            elif s < self._inherited(reg, n):                                                 # 系统自带的类，这一槽没对上：夹得住就信原生的
                below, above = ([m[0][i][0] for i in m[0] if (i < s) == left] for left in (True, False))
                if max(below, default=-1) < there < min(above, default=1 << 16):
                    fits.add(there)
        return fits.pop() if len(fits) == 1 and unsure <= fits else None


    def contradicts(self, reg, names, s, there, chosen):
        """候选类说法一致（chosen），但原生代码取的 there 哪个候选类都给不出来。OSObject 那几个槽从不挪，差太远的是两边没对齐，不算。"""
        if min(s, there) < 14 or abs(there - s) > 16:
            return False
        ranges = [self.slots(reg, n, s) for n in names if (reg.n12(n) or 0) > s and (m := reg.slot_map(n)) and s in m[0] and m[0][s][0] in chosen]
        return not any(low <= there <= high for low, high in ranges)


@lru_cache(maxsize=1)
def witness():
    return Witness() if PORT.NATIVE else None
