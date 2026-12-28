"""类型流推不出的指针按"字段集合"定类型：它访问过的 (偏移, 宽度) 全部落在某个类的已知字段集合里、且只有这一条继承线满足，就认定是这个类。

类型流只能从虚表、构造函数、符号签名出发往下传；回调/定时器/命令门的 owner、跨函数传的结构体都断在那里，断掉的指针字段偏移会静默不改
（上机：WLAN 的 AppleBCMWLANCore 0x1db0 有 891 处没改）。这里补上第二条证据，定出来的类型回灌给类型流继续传播，迭代到不再增加。

结果写进 ipsw/cache/derived/j72-ios13/receivers.json（prepare 在缺的时候自动生成，不入库）；人工核实的写在下面的 MANUAL。
"""
import bisect
import json
import sys
from collections import Counter, defaultdict

from patches.lib.epitaxy.classes import port
from patches.lib.parallel import Task, fork_map, put

PORT = port.current()

STORE = PORT.derived / "receivers.json"
ROUNDS = 6


FRESH = {}                                                               # 本进程刚推出来、还没写进文件的：{bundle: store}


MEMOS = {}                                                               # {bundle: 推断时留下的 Memo}，紧接着出改写方案时接着用


def load(bundle):
    """{"arg": {函数: {参数: 类}}, "load": {ldr 地址: 类}, "ret": {调用地址: 类}}"""
    d = FRESH[bundle] if bundle in FRESH else json.loads(STORE.read_text()).get(bundle, {}) if STORE.exists() else {}
    out = dict(arg=defaultdict(dict), load={}, ret={})
    manual = {k: {"class": c} for k, c in PORT.MANUAL.get(bundle, {}).items()}
    for k, v in {**d, **manual}.items():
        kind, addr, *r = k.split(":")
        if kind == "arg":
            out["arg"][int(addr, 16)][int(r[0])] = v["class"]
        else:
            out[kind][int(addr, 16)] = v["class"]
    return out


class Fields:
    """引擎一轮结果里，每个类被访问过的字段，以及每个类型不明的指针访问过的字段。"""

    def __init__(self, eng):
        self.eng, self.reg = eng, eng.reg
        self.starts = sorted(eng.entries)
        self.known = defaultdict(lambda: defaultdict(Counter))      # 类 → (偏移, 宽度) → 函数 → 次数
        self.unknown = defaultdict(lambda: defaultdict(set))        # 指针身份 → (偏移, 宽度) → 指令
        self.typed = defaultdict(lambda: defaultdict(set))          # (函数, 类) → 字段（留一验证用）
        self.callable = set()                                       # 经它虚调用过的指针身份
        vtload = set()
        for pc, values in eng.bases.items():
            d = eng.code.dec(pc)
            if d[0] != "mem" or d[7] in ("reg", "lit", "excl", "multi") or not isinstance(d[5], int):
                continue
            off = 0 if d[7] in ("post", "pairpost") else d[5]
            keys = [(off, d[6])] + ([(off + d[6], d[6])] if d[7].startswith("pair") else [])
            for v in values:
                if not isinstance(v, tuple):
                    continue
                if v[0] == "a" and v[1] is not None and d[1] and off:
                    vtload.add(v[1])
                if v[0] == "o" and off:
                    f = self.function(pc)
                    for k in keys:
                        self.known[v[1]][k][f] += 1
                        self.typed[(f, v[1])][k].add(pc)
                elif v[0] in ("e", "p", "n") and v[1] is not None:
                    for k in keys:
                        self.unknown[v[:2]][k].add(pc)
        for pc in vtload:
            for v in eng.bases.get(pc, ()):
                if isinstance(v, tuple) and v[0] in ("e", "p", "n"):
                    self.callable.add(v[:2])
        self.classes = [c for c in self.known if not c.startswith("plain@heap:")]
        self.valid = {c: self._valid(c) for c in self.classes}
        self.holders, self._tops = defaultdict(list), {}            # 字段 → 有它的类的序号
        for i, c in enumerate(self.classes):
            for k in self.valid[c]:
                self.holders[k].append(i)
        self.unsized = [c for c in self.classes if not self.reg.size12(c)]
        this = ((f, eng.entry_state(f)[0][0]) for f in self.starts)
        self.this = [(f, v[1]) for f, v in this if v and v[0] == "o"]         # this 类型已知的函数，按地址

    def function(self, pc):
        i = bisect.bisect_right(self.starts, pc) - 1
        return self.starts[i] if i >= 0 else None

    def related(self, a, b):
        return a == b or self.reg.lca(a, b) in (a, b)

    def _valid(self, cls):
        """这个类的对象上合法的字段：自己、祖先的，以及后代代码里落在本类大小内的 → 函数集合"""
        size = self.reg.size12(cls)
        out = defaultdict(Counter)
        for c in self.classes:
            up = c == cls or self.reg.lca(c, cls) == c
            down = not up and size and self.reg.lca(c, cls) == cls
            if up or down:
                for k, fs in self.known[c].items():
                    if up or k[0] < size:
                        out[k].update(fs)
        return out

    def match(self, fields, is_object, skip=None):
        """→ (类, 依据) 或 (None, 原因)。skip：留一验证时不算这个函数自己的证据。"""
        fields = {k for k in fields if k[0] >= 0x10}
        if not fields:
            return None, "没有字段"
        top = max(k[0] for k in fields)
        anchored = self._anchor(fields, top, skip)
        if anchored:
            return anchored
        hits = []
        for i in sorted(set.intersection(*(set(self.holders.get(k, ())) for k in fields))):
            c = self.classes[i]
            size = self.reg.size12(c)
            if size and top >= size:
                continue
            v = self.valid[c]
            support = [len(v[k]) - (skip in v[k]) for k in fields]
            if all(support):
                hits.append((c, min(support), sum(support)))
        if not hits:
            return None, "没有类的字段集合能盖住"
        names = [h[0] for h in hits]
        if any(not self.related(a, b) for a in names for b in names):
            return None, "不止一条继承线满足"
        best = min(hits, key=lambda h: len(self.reg.chain(h[0])))   # 最靠近根、又装得下所有字段的类
        if best[1] < 2:                                             # 只有一个函数佐证的字段：留一验证里的误判几乎全在这里
            return None, "佐证太少"
        strong = len(fields) >= 3 or (len(fields) == 2 and (is_object or top >= 0x200)) or (top >= 0x200 and best[1] >= 5)
        if not strong:
            return None, "证据不够"
        return best[0], f"{len(fields)} 个字段全部吻合且唯一（最弱一个有 {best[1]} 个函数佐证，最大偏移 {top:#x}）"

    def neighbour(self, f, fields):
        """同一个类的方法在代码段里连续：前后最近两个 this 已知的函数各两个都是同一个类，且这个类装得下、本类代码也用过其中的大偏移 → 就是它。"""
        i = bisect.bisect_left(self.this, (f, ""))
        near = {c for _, c in self.this[max(i - 2, 0):i] + self.this[i:i + 2]}
        if len(near) != 1 or not 2 <= i <= len(self.this) - 2:
            return None
        cls = near.pop()
        size, top = self.reg.size12(cls), max(k[0] for k in fields)
        if not size or top >= size or cls not in self.valid:
            return None
        big = [k for k in fields if k[0] >= 0x100]
        seen = [k for k in big if k in self.valid[cls]]
        return (cls, f"前后函数的 this 都是它，{len(fields)} 个字段装得下、{len(seen)} 个同类代码用过") if seen else None

    def _anchor(self, fields, top, skip):
        """最大偏移只有一条继承线的类装得下，且有一个 ≥0x200 的字段在这条线上至少 5 个函数用过：其余字段没见过也认。"""
        if top not in self._tops:
            sized = [c for c in self.classes if (self.reg.size12(c) or 0) > top]
            alone = sized and all(self.related(a, b) for a in sized for b in sized)
            self._tops[top] = min(sized, key=lambda c: len(self.reg.chain(c))) if alone else None
        best = self._tops[top]
        if best is None:
            return None
        for k in fields:
            if k[0] < 0x200:
                continue
            if any(k in self.valid[c] for c in self.unsized):          # 大小不明的私有类也有这个字段：不下结论
                return None
        support = max((len(who) - (skip in who) for k in fields if k[0] >= 0x200 for who in (self.valid[best].get(k, ()),)), default=0)
        if support < 5:
            return None
        return best, f"最大偏移 {top:#x} 只有这条继承线装得下，锚点字段有 {support} 个函数佐证"

    def validate(self):
        """留一：把类型已知的 (函数, 类) 当未知重推。→ 对 / 错 / 没下结论"""
        r, wrong = Counter(), []
        for (f, cls), fields in self.typed.items():
            if cls.startswith("plain@heap:"):
                continue
            got, _ = self.match(fields, False, skip=f)
            if got is None:
                r["未定"] += 1
            elif self.related(got, cls):
                r["对"] += 1
            else:
                r["错"] += 1
                wrong.append((f, cls, got))
        return r, wrong


def infer(bundle, ctx):
    from patches.lib.epitaxy.classes import rewrite as R
    from patches.lib.epitaxy.classes.rewrite_flow import Memo
    pins = dict(arg=defaultdict(dict), load={}, ret={})
    store, memo = {}, Memo()
    for turn in range(ROUNDS):
        _, eng = R.analyze(bundle, ctx, pins, memo, flow=True)
        if eng is None:                                                     # 没有代码的 kext
            return {}, ({}, []), ({}, [])
        F = Fields(eng)
        if turn == 0:
            first = F.validate()
        new = 0
        for ident, fields in F.unknown.items():
            if max(k[0] for k in fields) < 0x10:
                continue
            cls, why = F.match(fields, ident in F.callable)
            if cls is None and ident[0] == "e" and ident[1][1] == 0:
                cls, why = F.neighbour(ident[1][0], fields) or (None, why)
            if cls is None or cls.startswith("plain@"):
                continue
            kind, where = ident
            if kind == "e":
                f, r = where
                if r in eng.pinned.get(f, {}):
                    continue
                pins["arg"][f][r] = cls
                key = f"arg:{f:#x}:{r}"
            elif kind == "p":
                pins["load"][where] = cls
                key = f"load:{where:#x}"
            else:
                pins["ret"][where] = cls
                key = f"ret:{where:#x}"
            if key not in store:
                store[key] = {"class": cls, "evidence": f"第 {turn + 1} 轮：{why}"}
                new += 1
        print(f"  {bundle} 第 {turn + 1} 轮：新定 {new}", flush=True)
        if not new:
            break
    MEMOS[bundle] = memo
    return store, first, F.validate()


def settle(bundle, ctx):
    """推一个 kext 的指针类型，之后 load 就用它；返回 (store, None)。"""
    store, _, _ = infer(bundle, ctx)
    FRESH[bundle] = dict(sorted(store.items()))
    return store, None


def ahead():
    """后台推全部成员的指针类型。返回 {bundle: Task}：结果是 store，谁先推完谁先能用。"""
    from patches.lib.epitaxy.classes import rewrite as R
    from patches.lib.epitaxy.classes.family_spec import members
    ctx = R.shared()
    tasks = {b: Task() for b in members()}
    order = sorted(tasks, key=lambda b: -sum(len(raw) for _, raw in ctx.k12.code(b)))
    for b in order:
        tasks[b].start(lambda b=b: infer(b, ctx)[0])
        tasks[b]._child.close()                                             # 结果由别的子进程取：写端只留在算的那个手里，它没了读端立刻知道
    return tasks


def main(argv=None):
    from patches.lib.epitaxy.classes import rewrite as R
    args = list(argv if argv is not None else sys.argv[1:])
    write = "--write" in args
    ctx = R.shared()
    bundles = [a for a in args if not a.startswith("--")]
    results = fork_map(lambda b: infer(b, ctx), bundles, cost=lambda b: sum(len(raw) for _, raw in ctx.k12.code(b)))
    for b, (store, first, last) in zip(bundles, results):
        print(f"{b}: 定出 {len(store)} 个；留一验证 初始 {dict(first[0])}，最终 {dict(last[0])}")
        for f, c, g in last[1][:10]:
            print(f"    错：{f:#x} 实为 {c}，推成 {g}")
        print("   ", Counter(v["class"] for v in store.values()).most_common(12))
    if write:
        save({b: store for b, (store, _, _) in zip(bundles, results)})
    return 0


def save(stores):
    import fcntl
    with open(STORE.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        d = json.loads(STORE.read_text()) if STORE.exists() else {}
        d.update((b, dict(sorted(store.items()))) for b, store in stores.items())
        put(STORE, json.dumps(dict(sorted(d.items())), ensure_ascii=False, indent=1) + "\n")
