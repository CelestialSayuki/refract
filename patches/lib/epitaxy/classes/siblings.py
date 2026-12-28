"""拿两代内核都有的同源驱动当对照，推共有基类的旧槽 → 新槽。

要搬的驱动在新内核里没有同类时用：同一个基类，新内核自带的驱动（例如 A8 的 AppleH7ADBE0）两代都在，它自己覆盖的虚函数在两边虚表里的位置
就是基类的槽号对应；它访问基类字段的位置同理给出字段偏移（FACTS=load_fields(json)）。只收子类自己实现的、各子类没有分歧的、次序不倒的（挪了次序的要两个以上子类作证）；两头位移相同的空档按同一位移补上。facts 用 KEPT_VSLOTS=load(json)。由 steps 先跑。
"""
import bisect
import json
from collections import Counter, defaultdict
from pathlib import Path


FIELD_BASES = ("IOMobileFramebuffer", "IOMobileFramebufferLegacy")                       # 布局光看基类自己推不全、要靠子类驱动的


def _increasing(pairs):
    """[(旧, 新, 票)] 里票数最多的递增子序列。"""
    if all(x[1] < y[1] for x, y in zip(pairs, pairs[1:])):
        return [x[:2] for x in pairs]
    best = []
    for i, (a, b, w) in enumerate(pairs):
        prev = max((best[j] for j in range(i) if pairs[j][1] < b), default=(0, ()), key=lambda x: x[0])
        best.append((prev[0] + w, prev[1] + (i,)))
    return [pairs[i][:2] for i in max(best, default=(0, ()), key=lambda x: x[0])[1]]


def _where(slots):
    """{函数: [它在虚表里的位置]}"""
    out = defaultdict(list)
    for j, f in enumerate(slots):
        out[f].append(j)
    return out


def votes(reg, pairs, heirs, base, first):
    """{旧槽: Counter(新槽)}，只看子类（heirs）自己的实现。"""
    old, out = reg.vt12(base)[1], defaultdict(Counter)
    for name in heirs:
        a, b = reg.vt12(name), reg.vt13(name)
        if not a or not b:
            continue
        where, times = _where(b[1]), Counter(a[1])
        for i in range(first, min(len(old), len(a[1]))):
            f = a[1][i]
            hit = where.get(pairs.get(f), ())
            if f != old[i] and times[f] == 1 and len(hit) == 1:
                out[i][hit[0]] += 1
    return out


def mapping(reg, pairs, heirs, base, first):
    old, new = reg.vt12(base)[1], reg.vt13(base)[1]
    n12, n13, times, where = len(old), len(new), Counter(old), _where(new)
    got = [(i, c.most_common(1)[0][0], sum(c.values())) for i, c in sorted(votes(reg, pairs, heirs, base, first).items()) if len(c) == 1]
    voted = {i for i, *_ in got}
    for i, f in enumerate(old):                                                    # 基类自己的实现两边只出现一次的，也算一票
        j = where.get(pairs.get(f), ())
        if i >= first and len(j) == 1 and times[f] == 1 and i not in voted:
            got.append((i, j[0], 1))
    got = [x for x in got if x[1] < n13]
    out = dict(_increasing(sorted(got)))
    for i, j, w in got:                                                            # 基类里真挪了次序的：至少两个子类各自作证
        if w > 1 and i not in out and j not in out.values():
            out[i] = j
    keys = [first - 1, *sorted(out), n12]
    fixed = {first - 1: first - 1, n12: n13, **out}
    for i in range(first, n12):
        k = bisect.bisect_left(keys, i)
        if i not in out and fixed[keys[k]] - keys[k] == fixed[keys[k - 1]] - keys[k - 1]:
            out[i] = i + fixed[keys[k]] - keys[k]
    return dict(sorted(out.items()))


def fields(reg, old, new, pairs, owned, base):
    """owned：layouts.by_owner 的结果。[(旧偏移, 新偏移, 宽度)]：基类自有字段。先收 this 的票；其余配对函数里任意基址的访问，只收位移与相邻的 this 票相同的（别的类的同偏移字段混不进来）。"""
    from patches.lib.epitaxy import native
    from patches.lib.epitaxy.classes.rewrite_isa import decode
    lo, hi = reg.size12(reg.parent(base)) or 0, reg.size12(base)
    sure = {(a, b): (sum(who.values()), w, len(who)) for (a, b), (who, w) in owned.get(base, {}).items() if lo <= a}
    steps = sorted((a, b, n) for (a, b), (n, *_) in sure.items())
    top = {a: b for a, b, _ in sorted(steps, key=lambda x: x[2])}
    kept = [(a, b) for a, b in _increasing(steps) if top[a] == b]
    kept = [(a, b) for i, (a, b) in enumerate(kept)                                 # 孤证不算：要两个函数，或与相邻字段位移相同
            if sure[a, b][2] > 1 or any(y - x == b - a for x, y in kept[max(0, i - 1):i] + kept[i + 1:i + 2])]
    width = {a: sure[a, b][1] for a, b in kept}

    def accesses(words, at):
        out = {}
        for i, x in enumerate(words):
            d = decode(x, at + 4 * i)
            if d[0] == "mem" and d[7] in ("uimm", "imm9", "pair") and d[4] != 31:
                out[i] = d[5], d[6] * (2 if d[7] == "pair" else 1)
        return out
    owners = {reg.info12[n]["owner"] for n in reg.info12 if n != base and reg.derives(n, base)}
    spans = [(a, a + len(raw)) for o in owners for a, raw in reg.k12.code(o)]
    count, wide = defaultdict(Counter), {}
    for f, g in pairs.items():
        if not any(a <= f < b for a, b in spans):
            continue
        wa, wb = old.body(f), new.body(g)
        ua, ub = accesses(wa.tolist(), f), accesses(wb.tolist(), g)
        for i, j, n in native.matching_blocks(native.tokens(wa), native.tokens(wb)):
            for k in range(n):
                x, y = ua.get(i + k), ub.get(j + k)
                if x and y and lo <= x[0] < hi and x[1] == y[1]:
                    count[x[0]][y[0]] += 1
                    wide[x[0]] = max(wide.get(x[0], 1), x[1])
    got = dict(kept)
    for a, c in sorted(count.items()):
        if a in got:
            continue
        below = max((x for x in got if x < a), default=None)
        above = min((x for x in got if x > a), default=None)
        near = {got[x] - x for x in (below, above) if x is not None}
        b = next((b for b, _ in c.most_common() if b - a in near), None)
        if b is not None:
            got[a], width[a] = b, wide[a]
    return [(a, b, max(width[a], wide.get(a, 1))) for a, b in sorted(got.items())]


def dump(output):
    from patches.lib.epitaxy.classes import harvest, layouts, port, rewrite
    PORT = port.current()
    reg = rewrite.Context().reg.warm()
    pairs = {int(a): b for a, b in json.loads(harvest.ALL.read_text()).items()}
    pairs.update(reg.pairs)
    heirs = defaultdict(list)
    for name in reg.info12:
        for up in reg.chain(name)[1:]:
            heirs[up].append(name)
    out = {}
    for base in sorted(heirs):
        if not reg.vt12(base) or not reg.vt13(base) or base in ("OSObject", "IOService", "IORegistryEntry"):
            continue
        start = PORT.IOSERVICE_N12 if reg.derives(base, "IOService") else 12
        got = mapping(reg, pairs, heirs[base], base, start)
        if got and not all(i == j for i, j in got.items()):
            out[base] = [len(reg.vt12(base)[1]), len(reg.vt13(base)[1]), sorted(got.items())]
    old, new = harvest.view(reg.k12), harvest.view(reg.k13)
    owned = layouts.by_owner(reg, layouts.votes(reg, old, new, pairs))
    out[""] = {base: fields(reg, old, new, pairs, owned, base) for base in FIELD_BASES if base in out}
    Path(output).write_text(json.dumps(out))


def load_fields(path):
    """facts 的 FACTS：{基类: [(旧偏移, 新偏移, 宽度)]}。"""
    return {n: [tuple(x) for x in rows] for n, rows in json.loads(Path(path).read_text())[""].items()}


def load(path, *names):
    rows = json.loads(Path(path).read_text())
    return {n: dict(map(tuple, rows[n][2])) for n in names if n in rows}
