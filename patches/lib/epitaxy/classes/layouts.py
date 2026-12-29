"""保留类的字段布局 12→13：从两边配上的函数里 this 的访问偏移推出来。

类的虚函数入口 x0 就是 this；this 原样传给已配对的函数时继续跟进去。两边函数按指令骨架对齐，同一位置都用 this 访问内存（或取成员地址），
就给 12 偏移 → 13 偏移投一票。同一个 12 偏移的票合起来取多数，相邻的同位移偏移连成一段；两段之间位移不同、中间没有票的，留作未核对。
"""
import json
from collections import defaultdict
from functools import lru_cache

import numpy as np

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes import harvest
from patches.lib.epitaxy import native

PORT = port.current()

INF = 1 << 40
M, L = 1, 0                                                            # 同 rewrite_classes 的把握


def votes(reg, old, new, pairs):
    """{类: {(12 偏移, 13 偏移, 宽度): {投票的函数: 票重}}}。old/new 是 epitaxy.match.Image，pairs 是它配出的函数。"""
    todo = []
    for name in reg.info12:
        v12, v13 = reg.vt12(name), None if reg.ported(name) else reg.vt13(name)
        if v12 and reg.ported(name) and reg.twin(name):                  # 搬过来的类：近亲的同名类里配上的虚函数，投的是共同基类那段
            theirs = set(reg.twin(name)[1])
            todo += [(f, name) for f in v12[1] if pairs.get(f) in theirs]
        found = v12 and v13 and reg.size12(name) and reg.slot_map(name)
        if found:
            todo += [(v12[1][i], name) for i, (j, _) in found[0].items() if i < len(v12[1]) and j < len(v13[1]) and pairs.get(v12[1][i]) == v13[1][j]]
    out, seen = defaultdict(lambda: defaultdict(dict)), set()
    done = old.__dict__.setdefault("_compared", {}).setdefault(id(new), {})     # 对过的函数对记着：配置换一版再投票时只对变了的
    while todo:                                                         # 一轮是调用深一层
        fresh = [x for x in sorted({(x, pairs[x]) for x, _ in todo}) if x not in done]
        done.update(zip(fresh, native.layouts(old, new, fresh)) if fresh else ())
        level, todo = set(todo) - seen, []
        seen |= level
        for x, name in level:
            fields, calls, weight = done[x, pairs[x]]
            for step in fields:
                out[name][step][x] = weight
            for a, b in calls:
                a, b = old.resolve(a) or a, new.resolve(b) or b
                if pairs.get(a) == b:
                    todo.append((a, name))
    return out


def by_owner(reg, votes):
    """把票记到字段真正所在的类（祖先里最早长到这个偏移之外的那个）：{类: {(12 偏移, 13 偏移): [{函数: 票重}, 最大宽度]}}。
    这样子类函数、兄弟类函数访问同一段父类字段，票自然合在一起。"""
    out = defaultdict(dict)
    for name, steps in votes.items():
        sizes = [(reg.size12(c), c) for c in reversed(reg.chain(name)) if reg.size12(c)]
        for (a, b, w), who in steps.items():
            home = next((c for size, c in sizes if a < size), None)
            if home and a >= 0 and b >= 0:
                entry = out[home].setdefault((a, b), [{}, 1])
                entry[0].update(who)
                entry[1] = max(entry[1], w)
    return out


def points(reg, fields, name):
    """[(12 偏移, 13 偏移, 票数, 宽度)]，两侧都递增（字段不会换先后）；冲突的留下总票数最多的一串。
    父类末尾就是子类第一个字段，也算一票。"""
    chain = reg.chain(name)
    steps = [(a, b, sum(who.values()), w) for c in chain for (a, b), (who, w) in fields.get(c, {}).items()]
    steps += [(reg.size12(c), reg.size13(c), 1, 8) for c in chain[1:] if reg.size12(c) and reg.size13(c)]
    steps += [(a, b, 2, w) for c in chain for a, b, w in PORT.FACTS.get(c, ())]
    if not steps:
        return []
    steps.sort()
    return [steps[k] for k in native.heaviest(*np.array(steps).T[:3])]


def _join(runs):
    out = []
    for run in runs:
        if out and out[-1][2] == run[2]:
            out[-1][1], out[-1][3] = run[1], out[-1][3] + run[3]
        else:
            out.append(list(run))
    return out


def own_shift(name, size12, size13):
    """基类大小变了，搬过来的子类自己的字段挪多少。整段搬运时基类缩小就留在原位（空着不用），免得对齐的批量读写编不出来。"""
    keep = PORT.SPLIT_OLD or PORT.OWN_SHIFT
    return PORT.OWN_SHIFT.get(name, max(0, size13 - size12) if keep else size13 - size12)


def table(name, points, size12, size13):
    """[(12 起, 12 止, 位移或 None, 把握)]。同位移的相邻偏移连成一段；只有一个函数撑着的段不算；两段之间没有票的留 None。"""
    runs = [[0, 0, 0, 2]]                                               # 起、止、位移、票数
    for a, b, n, w in points:
        runs.append([a, a + w, b - a, n])
    runs.append([size12, INF, own_shift(name, size12, size13), 2])
    joined = _join(r for r in _join(runs) if r[3] > 1.2)
    out = []
    for (lo, hi, shift, _), after in zip(joined, joined[1:] + [[INF]]):
        hi = min(hi, after[0])
        if out and out[-1][1] < lo:
            out.append((out[-1][1], lo, None, L))
        out.append((lo, hi, shift, M))
    return out


def pin(rows, moved):
    """把挪了先后次序的字段 [(12 偏移, 13 偏移, 宽度)] 钉进表里。"""
    for a, b, w in moved:
        cut = [(max(lo, x), min(hi, y), d, q) for lo, hi, d, q in rows for x, y in ((0, a), (a + w, INF)) if max(lo, x) < min(hi, y)]
        rows = sorted([*cut, (a, a + w, b - a, M)], key=lambda r: r[0])
    return rows


TABLES = harvest.OUT.with_name("layouts.json")


@lru_cache(maxsize=1)
def load():
    return {name: [tuple(row) for row in rows] for name, rows in json.loads(TABLES.read_text()).items()} if TABLES.exists() else {}


def derive(reg, old, new, pairs):
    """全部保留类里需要改的：{类: 表}。"""
    fields = by_owner(reg, votes(reg, old, new, pairs))
    out = {}
    for name in reg.info12:
        a, b = reg.size12(name), reg.size13(name)
        if a and b and not reg.ported(name):
            rows = pin(table(name, points(reg, fields, name), a, b), PORT.MOVED_FIELDS.get(name, ()))
            if len(rows) > 1:
                out[name] = rows
    return out


def main():
    from patches.lib.epitaxy.classes.rewrite import shared
    TABLES.unlink(missing_ok=True)
    load.cache_clear()
    reg = shared().reg
    pairs = {int(a): b for a, b in json.loads(harvest.ALL.read_text()).items()}
    found = derive(reg, harvest.view(reg.k12), harvest.view(reg.k13), pairs)
    TABLES.write_text(json.dumps(found))
    load.cache_clear()
    print(f"字段布局：{len(found)} 个保留类的字段挪过位置，写到 {TABLES}")
