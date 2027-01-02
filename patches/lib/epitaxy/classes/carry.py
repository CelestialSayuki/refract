"""整段搬运一个 kext 时，类布局变化要做的前后处理。旧、新都是分段预链接内核（PORT.SPLIT_OLD），段由搬运器原样搬，这里只管跟类有关的：

搬之前  edits      指令里写死的虚槽号、字段偏移、实例大小（rewrite 的计划），先改进旧内核的副本
        overrides  外部地址的对应：同名类的虚表、元类、继承槽按类对，其余按全内核匹配
搬之后  finish     每个类的虚表照新父类重建（变长的另找地方放、改引用）；KEPT_IN 里的旧类整个换成新内核那份：
                   调用、虚表、元类引用都转过去，旧类不再注册；kalloc_type 里的大小跟着改

继承槽：函数在别的 kext 里，或与旧父类同槽的函数体相同（头文件里的内联虚函数每个类各编一份）→ 用新父类的；其余是自己的实现。
"""
import bisect
import json
import struct
from functools import cached_property

import numpy as np

from patches.lib.kernel.image import qwords
from patches.lib.epitaxy.classes import data, harvest, port, rewrite
from patches.lib.epitaxy.classes import stack
from patches.lib.epitaxy.classes.rewrite_flow import Code
from patches.lib.epitaxy.classes.rewrite_isa import decode
from patches.lib.epitaxy.classes.twin import disagreements
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.emit import add_slots

PORT = port.current()
RET = 0xd65f03c0


def body(k, a, bundle, limit=256):
    """函数 a 的内容，和所在位置无关：往外跳的、adrp 记绝对目标，里面的跳转原样。找不到结尾返回 None。"""
    lo, raw = next(((lo, raw) for lo, raw in k.code(bundle) if lo <= a < lo + len(raw)), (0, b""))
    words = struct.unpack_from(f"<{min(limit, (lo + len(raw) - a) // 4)}I", raw, a - lo) if raw else ()
    out, reach = [], 0                                                                   # reach：往前跳得最远的那条
    for i, x in enumerate(words):
        d = decode(x, a + 4 * i)
        inner = None
        if x & 0x7c000000 == 0x14000000:
            inner = d[1] if d[0] == "b" else None
            if d[0] == "bl" or not a <= d[1] < a + 4 * limit or d[1] > a + 4 * max(i, reach) + 4:
                inner, x = None, (x >> 26, d[1])
        elif x & 0xff000010 == 0x54000000 or x & 0x7e000000 == 0x34000000:
            inner = a + 4 * i + (((x >> 5 & 0x7ffff) ^ 0x40000) - 0x40000) * 4
        elif x & 0x7e000000 == 0x36000000:
            inner = a + 4 * i + (((x >> 5 & 0x3fff) ^ 0x2000) - 0x2000) * 4
        elif x & 0x1f000000 == 0x10000000:
            x = (x & 0x9f00001f, ((a + 4 * i) & ~0xfff if x >> 31 else a + 4 * i) + ((((x >> 5 & 0x7ffff) << 2 | x >> 29 & 3) ^ 0x100000) - 0x100000 << (12 if x >> 31 else 0)))
        out.append(x)
        if inner:
            reach = max(reach, (inner - a) // 4)
        if i >= reach and (x == 0xd65f03c0 or isinstance(x, tuple) and x[0] == 5):
            return tuple(out)
    return None


def known(ctx):
    """（函数对应, 数据对应）。"""
    if "known" not in ctx.__dict__:
        pairs = {int(a): b for a, b in json.loads(harvest.ALL.read_text()).items()}
        homes = {}
        for k in (ctx.k12, ctx.k13):
            spans = sorted((lo, lo + len(raw), b) for b in k.kernel.kexts for lo, raw in k.code(b))
            homes[k] = [x[0] for x in spans], spans

        def owner(k, a):
            starts, spans = homes[k]
            i = bisect.bisect_right(starts, a) - 1
            return spans[i][2] if i >= 0 and a < spans[i][1] else None
        for a, b in ctx.reg.pairs.items():                                          # 两张表不一致时，要对到同一个 kext 里的那个
            mine = pairs.get(a)
            if mine is None or mine == b or owner(ctx.k13, mine) != owner(ctx.k12, a) or owner(ctx.k13, b) == owner(ctx.k12, a):
                pairs[a] = b
        ctx.known = pairs, {int(a): b for a, b in json.loads(harvest.DATA.read_text()).items()}
    return ctx.known


class Carry:
    def __init__(self, ctx, bundle, analyzed=None):
        self.ctx, self.reg, self.bundle = ctx, ctx.reg, bundle
        self.k12, self.k13 = ctx.k12, ctx.k13
        self.plan, self.engine = analyzed or rewrite.analyze(bundle, ctx)
        self.code = self.engine.code
        self._manual()
        self.pairs, self.data = known(ctx)
        self.segments = {s["name"]: s for s in self.k12.kernel.ksegments(bundle)}
        mine = {n: i for n, i in self.reg.info12.items() if i["owner"] == bundle}
        self.classes = [n for n in mine if n not in PORT.KEPT_IN]
        self.replaced = [n for n in mine if n in PORT.KEPT_IN]
        self.tables = {}
        self.moved = dict(layout=[], addresses={})                                       # 先搬的 kext：段、换了地方的虚表；轮到自己搬时才知道
        self.against = {}                                                                # 外部地址和近亲引用的不同：{旧: (采用的, 近亲的)}
        self.parents = set()                                                             # 用到了哪些先搬的 kext 的虚表
        for name in sorted(self.classes, key=lambda n: len(self.reg.chain(n))):          # 父类先
            if self.reg.vt12(name):                                                       # 抽象类没有自己的虚表
                self.tables[name] = self._table(name)
        self.embedded = {n: t for n in self.tables if (t := self._embedded(n))}
        self.redirect = self._redirects()
        self.live, self.calls = self._live()
        self._used = None
        self._check()

    def _manual(self):
        """WORDS（人工核对过的改动）和栈上变大的结构（stack.py），盖过引擎在同一处的结论。"""
        words = {a: w for a, w in PORT.WORDS.items() if self.code.contains(a)}
        for base, raw in self.k12.code(self.bundle) if self.bundle in PORT.GROWN_STACK else ():
            words = stack.rewrites(struct.unpack(f"<{len(raw) // 4}I", raw[:len(raw) // 4 * 4]), base, PORT.GROWN_STACK[self.bundle]) | words
        for rows in (self.plan, self.plan.unknown, self.plan.failures, self.plan.field_unknown) if words else ():
            rows[:] = [r for r in rows if (r["address"] if isinstance(r, dict) else r.address) not in words]
        for a, (old, new) in words.items():
            if old is None:                                                              # 停用代码的位置，不核对
                old = self.code.word(a)
            if callable(new):
                new = new(old)
            if self.code.word(a) != old:
                raise ValueError(f"{a:#x}: WORDS 登记的原指令 {old:#010x} 不对")
            self.plan.append(rewrite.Rewrite(a, old, None, "words", "WORDS", "high", tramp=list(new)) if isinstance(new, tuple) else rewrite.Rewrite(a, old, new, "words", "WORDS", "high"))

    # ---- 类
    def _section(self, name):
        return next((s for s in self.segments["__DATA_CONST"]["sections"] if s["name"] == name), dict(addr=0, size=0))

    def _words(self, name):
        s = self._section(name)
        if not s["size"]:                                                                # 13 的驱动没有 __kalloc_type
            return s["addr"], ()
        return s["addr"], struct.unpack(f"<{s['size'] // 8}Q", self.k12.kernel.read(s["addr"], s["size"]))

    def _own(self, f):
        return self.code.contains(f)

    def _ported(self, f):
        """在一起搬的别的 kext 里（抽象父类自己实现的槽）。"""
        return any(lo <= f < lo + len(raw) for b in PORT.ORDER for lo, raw in self.k12.code(b))

    def _body(self, f):
        return data.body(self.k12.kernel, f)

    def _parent_table(self, name):
        """(旧父类槽, 新父类槽)；新父类槽里搬进来的类用旧地址（带 own 标记）。"""
        up = self.reg.parent(name)
        while self.reg.ported(up) and not self.reg.vt12(up):                             # 一起搬的抽象父类：它新增的槽已经并在本类里
            up = self.reg.parent(up)
        old = self.reg.vt12(up)
        if up in self.tables:
            return old[1], self.tables[up]
        if self.reg.ported(up) and up not in PORT.KEPT_IN:
            self.parents.add(self.reg.info12[up]["owner"])
            return old[1], self._elsewhere(up)
        new = self.reg.vt13(up)
        if not old or not new:
            raise ValueError(f"{name}: 父类 {up} 的虚表没找到")
        return old[1], [("new", x) for x in new[1]]

    def _elsewhere(self, name):
        """先搬的 kext 里的类的新虚表。只看旧代码和槽号就能算，不用等它搬完。"""
        tables = self.ctx.__dict__.setdefault("tables", {})
        if name not in tables:
            other = Carry.__new__(Carry)
            other.__dict__.update(self.__dict__, bundle=self.reg.info12[name]["owner"], tables={})
            other.code = Code(self.k12.code(other.bundle))
            tables[name] = other._table(name)
            self.parents |= other.parents
        return tables[name]

    def _table(self, name):
        """新虚表：[("own", 旧地址) 或 ("new", 新内核地址)]。"""
        start, slots = self.reg.vt12(name)
        if name in PORT.UNBORN:                                                          # 不会被调用，继承来的对不上就指到 panic
            return [("own", f) if self._own(f) else ("new", self.pairs.get(f) or self.k13.symbols["_panic"]) for f in slots]
        old, new = self._parent_table(name)
        mapping, _, size, _ = self.reg.slot_map(name)
        out = list(new) + [None] * (size - len(new))
        gone = {i for c in self.reg.chain(name) for i in PORT.GONE_SLOTS.get(c, ())}
        for i, f in enumerate(slots):
            inherited = i < len(old) and (f == old[i] or not self._own(f) or self._body(f) == self._body(old[i]))
            if inherited:
                continue
            if i not in mapping and i in gone:
                continue
            if i not in mapping:
                raise ValueError(f"{name}: 自己实现的槽 {i}（{f:#x}）没有新槽号")
            out[mapping[i][0]] = ("own", f) if self._own(f) or self._ported(f) else ("new", self.pairs[f])
        for c in self.reg.chain(name):
            for j, to in PORT.NEW_SLOTS.get(c, {}).items():
                out[j] = to if isinstance(to, tuple) else ("new", to)
        if None in out:
            raise ValueError(f"{name}: 新虚表有空槽 {[i for i, x in enumerate(out) if x is None]}")
        return out

    def _embedded(self, name):
        """新基类内嵌的接口对象，本类要自己的一份附加虚表：{对象内偏移: [("new", 新内核地址) 或 ("thunk", 目标)]}，目标同 _table 的项。
        接口方法是 INTERFACES 登记的旧槽实现；基类那份转到主虚表、而主虚表这一槽被本类覆盖了的，跟着转。和基类完全一样就不用。"""
        chain, old = self.reg.chain(name), self.reg.vt12(name)[1]
        if self.k12.symbols["___cxa_pure_virtual"] in old:                               # 抽象类：对象构造完就换成子类的了
            return {}
        base = next(c for c in chain if not self.reg.ported(c))
        kept = self.reg.vt12(base)
        if kept and len(old) < len(kept[1]):                                              # 虚表比登记的父类还短：C++ 上并不继承它（AppleCSI2CDevice）
            return {}
        up, wanted = self.reg.vt13(base), {k: v for c in chain for k, v in PORT.INTERFACES.get(c, {}).items()}
        before = kept and data.secondaries(self.k12.kernel, kept[0], len(kept[1]))
        out = {}
        for top, slots in data.secondaries(self.k13.kernel, up[0] - 16, len(up[1])) if up and not before else ():
            at, table = (1 << 64) - top, []
            for i, f in enumerate(slots):
                own = wanted.get(at, {}).get(i)
                if own is not None and (self._own(old[own]) or self._ported(old[own])):
                    table.append(("thunk", ("own", old[own])))
                    continue
                first, second = struct.unpack("<2I", self.k13.kernel.read(f, 8))
                to = isa.branch_target(second, f + 4) if first == 0xd1000000 | at << 10 and second >> 26 == 5 else None      # sub x0, x0, #at; b
                j = next((j for j, x in enumerate(up[1]) if x == to and self.tables[name][j] != ("new", x)), None) if to else None
                table.append(("new", f) if j is None else ("thunk", self.tables[name][j]))
            out[at] = table
        missed = {(at, i) for at, t in wanted.items() for i in t} - {(at, i) for at, t in out.items() for i, x in enumerate(t) if x[0] == "thunk"}
        if any(self._own(old[wanted[at][i]]) for at, i in missed):
            raise ValueError(f"{name}: 登记的接口方法没接上 {sorted(missed)}")
        if not any(x[0] == "thunk" for t in out.values() for x in t):
            out = {}
        pure = self.k13.symbols["___cxa_pure_virtual"]
        left = [i for i, x in enumerate(self.tables[name]) if x == ("new", pure)] + [f"{at:#x}/{i}" for at, t in out.items() for i, x in enumerate(t) if x == ("new", pure)]
        if left:
            raise ValueError(f"{name}: 新基类的纯虚函数没有实现，槽 {left}")
        return out

    def _new_class(self, name):
        """新内核里这个类的 (元类对象, 虚表槽 0)；没有给 None。"""
        vt = self.reg.vt13(name)
        info = self.reg.info12.get(name)
        found = self.reg._c13.get(PORT.KEPT_IN.get(name, info and info["owner"]), {}).get(PORT.RENAMED.get(name, name))
        return found and found["meta"], vt and vt[0]

    def _class_addresses(self, names):
        """这些类的元类对象和虚表头：{旧地址: 新地址}。虚表头 = 槽 0 前 0x10，代码两种都取。"""
        out = {}
        for name in names:
            info = self.reg.info12[name]
            meta, vt = self._new_class(name)
            if meta and info["meta"]:
                out[info["meta"]] = meta
            if vt and info["vt"]:
                out[info["vt"]], out[info["vt"] + 16] = vt - 16, vt
                word = lambda kernel, a: struct.unpack("<Q", kernel.read(a, 8))[0]
                if meta and word(self.k12.kernel, info["vt"] - 16) == info["meta"] and word(self.k13.kernel, vt - 32) == meta:
                    out[info["vt"] - 16], out[info["vt"] - 8] = vt - 32, vt - 24        # 类的 metaClass / superClass 常量，紧挨在虚表前面
        return out

    # ---- 换成新内核那份的旧类
    def _used_slots(self):
        """新虚表和附加虚表里用到的旧函数。"""
        slots = [x for t in self.tables.values() for x in t] + [x[1] for e in self.embedded.values() for t in e.values() for x in t if x[0] == "thunk"]
        return {f for kind, f in slots if kind == "own"}

    def _redirects(self):
        """本 kext 里的旧地址 → 新内核地址：KEPT_IN 的类的虚表、元类，和在新 kext 里配得上的函数。"""
        out = self._class_addresses(self.replaced)
        homes = {PORT.KEPT_IN[n] for n in self.replaced}
        spans = [(base, base + len(raw)) for home in homes for base, raw in self.k13.code(home)]
        ours = self._used_slots()
        for f in sorted(self.engine.entries):
            to = self.pairs.get(f)
            if to and f not in ours and any(lo <= to < hi for lo, hi in spans):
                out[f] = to
        return out

    def _live(self):
        """搬过去还会执行到的代码：自己的类用到的函数，沿直接跳转走；转到新内核的函数不再进去。"""
        gone = {self.reg.info12[n]["meta"] for n in self.replaced}
        roots = self._used_slots()
        kmod = self.k12.kernel.kexts[self.bundle]["_PrelinkKmodInfo"]
        roots |= set(struct.unpack("<QQ", self.k12.kernel.read(kmod + 0xb4, 16)))
        for section in ("__mod_init_func", "__mod_term_func"):
            roots |= {f for f in self._words(section)[1] if not self._registers(f) & gone}
        for name in self.classes:
            meta = self._meta_vtable(name)
            roots |= {f for f in meta if self._own(f)}
        roots |= {f for f in self._from_data() if f not in self.redirect}
        roots |= self.ctx.inbound()                                                      # 一起搬的别的 kext 直接调进来的，以及它们的类继承的（抽象父类自己没有虚表）
        for name, info in self.reg.info12.items():
            if info["owner"] in PORT.ORDER and info["owner"] != self.bundle and self.reg.vt12(name) and any(self.reg.info12[c]["owner"] == self.bundle for c in self.reg.chain(name)[1:] if c in self.reg.info12):
                roots |= set(self.reg.vt12(name)[1])
        todo, seen, calls = sorted(f for f in roots if self._own(f)), set(), {}
        while todo:
            a = todo.pop()
            while a not in seen and self.code.contains(a):
                seen.add(a)
                d = self.code.dec(a)
                target = d[1] if d[0] in ("b", "bl") else d[-1] if d[0] in ("bcond", "cbz", "tbz") else None
                if target is not None and self._own(target):
                    if target in self.redirect:
                        calls[a] = target
                    else:
                        todo.append(target)
                elif d[0] == "br":
                    todo += self.engine.jump_table(a) or []
                elif d[0] == "adrp" and self.code.contains(a + 4):              # 回调：取本 kext 函数的地址
                    t = isa.address_target(self.code.word(a), self.code.word(a + 4), a)
                    if t is not None and self._own(t) and t not in self.redirect:
                        todo.append(t)
                elif d[0] == "adr" and self._own(d[2]) and d[2] not in self.redirect and self.code.word(d[2]) < 0xffff0000 \
                        and not any(self.code.contains(x) and self.code.dec(x)[0] == "mem" and self.code.word(x) >> 5 & 31 == d[1] for x in range(a + 4, a + 24, 4)):
                    todo.append(d[2])                                                       # 同上，离得近的只用一条 adr；跳转表（负的偏移、紧接着就读）不算
                if d[0] in ("ret", "b", "br", "stop"):
                    break
                a += 4
        return seen, calls

    def _from_data(self):
        """数据里（虚表、注册函数表以外）的指针指到的本 kext 函数：sysctl、回调表之类，代码里看不到有谁调。"""
        skip = [(v, v + 16 + 8 * n) for v, n in self.reg.vts12.items() if v not in self.engine.plain]     # 非 OSObject 的类不重建虚表，槽函数只能从这里算进来
        skip += [(x["addr"], x["addr"] + x["size"]) for x in map(self._section, ("__mod_init_func", "__mod_term_func", "__got"))]
        spans = [(s["vm"], s["vm"] + s["fs"]) for n, s in self.segments.items() if n in ("__DATA", "__DATA_CONST")]
        skip = [(lo, hi) for lo, hi in skip if any(a <= lo < b for a, b in spans)]
        slots = np.sort(np.fromiter(self.k12.kc.pointer_slots(), np.uint64))
        at = lambda x: int(np.searchsorted(slots, np.uint64(x)))
        keep = np.zeros(len(slots), bool)
        for want, ranges in ((True, spans), (False, skip)):
            for lo, hi in ranges:
                keep[at(lo):at(hi)] = want
        return set(qwords(self.k12.kernel, slots[keep]).tolist())

    def _registers(self, f):
        """初始化/清理函数 f 里取进 x0（或先放在 x19 以上）的地址：元类对象。x1 是名字、x2 是父元类，不算。"""
        out = set()
        for a in range(f, f + 0x1000, 4):
            if not self.code.contains(a) or self.code.word(a) == RET or self.code.dec(a)[0] == "b":
                break
            if self.code.contains(a + 4) and not 1 <= self.code.word(a) & 31 <= 18:
                out.add(isa.address_target(self.code.word(a), self.code.word(a + 4), a))
        return out - {None}

    def _meta_vtable(self, name):
        """元类虚表的槽：构造元类时写进去的那张。抽象类的也算。"""
        head = self._meta_heads().get(self.reg.info12[name]["meta"])
        if head is None:
            raise ValueError(f"{name}: 没找到元类虚表")
        n = self.reg.vts12[head]
        return struct.unpack(f"<{n}Q", self.k12.kernel.read(head + 16, 8 * n))

    def _meta_heads(self):
        """{元类对象: 它的虚表头}：顺着每个初始化函数跟踪寄存器里的地址，看往元类对象开头写了哪张虚表。构造放在单独小函数里的也跟进去。"""
        if "_heads" in self.__dict__:
            return self._heads
        out = {}

        def walk(f, regs, deep):
            for a in range(f, f + 0x4000, 4):
                if not self.code.contains(a) or self.code.word(a) == RET:
                    return
                w = self.code.word(a)
                rd, rn, rm = w & 31, w >> 5 & 31, w >> 16 & 31
                if w & 0x1f000000 == 0x10000000:                                         # adr / adrp
                    imm = ((w >> 5 & 0x7ffff) << 2 | w >> 29 & 3) - ((w >> 23 & 1) << 21)
                    regs[rd] = (a & ~0xfff) + (imm << 12) if w >> 31 else a + imm
                elif w & 0xff800000 == 0x91000000:                                       # add xD, xN, #imm
                    regs[rd] = regs[rn] + ((w >> 10 & 0xfff) << 12 * (w >> 22 & 1)) if regs.get(rn) else None
                elif w & 0xffe0ffe0 == 0xaa0003e0:                                       # mov xD, xM
                    regs[rd] = regs.get(rm)
                elif w & 0xffc00000 == 0xf9000000 or w & 0xffe00c00 == 0xf8000400 or w & 0xffe00c00 == 0xf8000c00:      # str xT, [xN, #imm]（含前后变址）
                    at = (regs.get(rn) or 0) + ((w >> 10 & 0xfff) * 8 if w & 0xffc00000 == 0xf9000000 else 0)
                    if at in self.reg.meta12:
                        value = regs.get(rd)
                        head = next((h for h in ((value or 0) - 16, value) if h in self.reg.vts12), None)
                        if head:
                            out[at] = head
                elif w >> 26 in (0x25, 5):                                               # bl / b
                    this, target = regs.get(0), isa.branch_target(w, a)
                    if this in self.reg.meta12 and deep and self.code.contains(target):
                        walk(target, {0: this}, deep - 1)
                    if w >> 26 == 5:
                        if not f <= target < a + 0x400 or target <= a:
                            return
                        continue
                    regs = {r: v for r, v in regs.items() if r > 18}
                    regs[0] = this                                                       # 构造函数返回 this
                elif w & 0x0a000000 == 0x08000000:                                       # 其他读写：读进来的值不知道
                    if w & 0x00400000:
                        regs[rd] = None
                        if w & 0x3a000000 == 0x28000000:
                            regs[w >> 10 & 31] = None
                else:
                    regs[rd] = None
        for f in self._words("__mod_init_func")[1]:
            walk(f, {}, 2)
        self._heads = out
        return out

    @cached_property
    def addresses(self):
        """会执行到的代码里两条一组取的地址：[(第一条, 取的地址)]。"""
        rows = ((a, isa.address_target(self.code.word(a), self.code.word(a + 4), a)) for a in sorted(self.live) if self.code.contains(a + 4))
        return [(a, t) for a, t in rows if t is not None]

    def used(self, a):
        """外部地址 a 还有没有会执行到的代码在用（直接跳转、adrp+add、经 GOT 取）。"""
        if self._used is None:
            self._used = set()
            for pc in self.live:
                t = isa.branch_target(self.code.word(pc), pc)
                if t is None and self.code.contains(pc + 4):
                    word, after = self.code.word(pc), self.code.word(pc + 4)
                    t = isa.address_target(word, after, pc)
                    if t is None and word & 0x9f000000 == 0x90000000 and after & 0xffc00000 == 0xf9400000 and (after >> 5) & 31 == word & 31:
                        at = isa.adr_target(word, pc) + ((after >> 10) & 0xfff) * 8
                        s = self._section("__got")
                        t = struct.unpack("<Q", self.k12.kernel.read(at, 8))[0] if s["addr"] <= at < s["addr"] + s["size"] else at
                if t not in PORT.INLINE:
                    self._used.add(t)
        return a in self._used

    def is_code(self, a):
        return any(lo <= a < lo + len(raw) for lo, raw in self.k12.texts())

    def _check(self):
        lost = [r for r in self.plan if r.changed and r.new is None and not r.tramp and r.address in self.live]
        if lost:
            raise ValueError(f"{self.bundle}: 该改却没有新指令 {[hex(r.address) for r in lost]}")
        wrong, self.compared = disagreements(self.reg, self.ctx.twin(self.bundle), [r for r in self.plan if r.address in self.live])
        self.differs = [x for x in wrong if x[0] not in PORT.SETTLED]
        self.direct = {}                                                             # 虚调用的 blr/br → 新内核函数
        for u in self.plan.unknown:
            to = PORT.DIRECT.get((u.get("receiver"), (u.get("off") or 0) // 8))
            if to and u["kind"] == "vcall" and u.get("call"):
                self.direct[u["call"]] = to
                u["reason"] = None
        bad = [u if isinstance(u, dict) else vars(u) for u in [*self.plan.unknown, *self.plan.failures, *self.plan.field_unknown]]
        self.open = [u for u in bad if u["address"] in self.live and u["address"] not in PORT.SETTLED and u.get("reason", u) is not None]
        if self.open:
            raise ValueError(f"{self.bundle}: 还有没定论的地方\n" + "\n".join(f"  {u['address']:#x} {u.get('reason') or u.get('detail')}" for u in self.open))

    # ---- 搬之前
    def edits(self):
        out = {r.address: (r.old, r.new) for r in self.plan if r.new is not None and r.new != r.old and r.address in self.live}
        for pc in self.live if PORT.INLINE else ():
            word = self.code.word(pc)
            if word >> 26 == 0x25 and isa.branch_target(word, pc) in PORT.INLINE:
                out[pc] = word, PORT.INLINE[isa.branch_target(word, pc)]
        return out | PORT.CODE_EDITS.get(self.bundle, {})

    def donor(self, kc):
        """改好指令的旧内核。"""
        data = bytearray(kc.k.data)
        for address, (old, new) in self.edits().items():
            at = self.k12.kernel.offset(address, 4)
            if struct.unpack_from("<I", data, at)[0] != old:
                raise ValueError(f"{address:#x}: 不是 {old:#010x}")
            struct.pack_into("<I", data, at, new)
        return kc.patched(bytes(data))

    def double(self, a):
        """编译器会留下几份一模一样的函数（链表取头、构造函数的两个版本），新内核少留一份时按内容用另一份：同一个 kext 里与 a 逐条相同、
        已经对上的那些，在新内核里也得彼此相同。"""
        home = next((b for b in self.k12.kernel.kexts if any(lo <= a < lo + len(raw) for lo, raw in self.k12.code(b))), None)
        mine = home and body(self.k12, a, home)
        if not mine:
            return None
        spans = [(lo, lo + len(raw)) for lo, raw in self.k12.code(home)]
        there = PORT.SAME_AS.get(home, home)
        same = sorted((f for f in self.pairs if f != a and any(lo <= f < hi for lo, hi in spans) and body(self.k12, f, home, len(mine)) == mine), key=lambda f: abs(f - a))
        bodies = {body(self.k13, self.pairs[f], there) for f in same}
        return self.pairs[same[0]] if len(bodies) == 1 and None not in bodies else None

    def overrides(self, externals, resolve, current=None, force=False):
        """外部地址的对应，几条独立的路对照：类/全内核匹配（这里的）、搬运器自己的 resolve、同族近亲引用的。
        返回 (交给搬运器的, 两边都给出且一致的个数, 冲突 [(旧, 这里的, 搬运器的)], 都没有的)。"""
        by_class = self._class_addresses([n for n, i in self.reg.info12.items() if n not in self.classes and i["owner"] != self.bundle
                                          and (i["vt"] in externals or i["meta"] in externals or any((i["vt"] or 0) + d in externals for d in (16, -16, -8)))])
        by_slot = {}
        for name in self.tables:
            for i, f in enumerate(self.reg.vt12(name)[1]):
                mapping = self.reg.slot_map(name)[0]
                if not self._own(f) and i in mapping and self.tables[name][mapping[i][0]][0] == "new":
                    by_slot.setdefault(f, set()).add(self.tables[name][mapping[i][0]][1])
        rebase = lambda to: self.rebase(to, current or self.k13.kernel)
        manual = {a: rebase(to) for a, to in PORT.MANUAL.items() if isinstance(a, int)}      # 按 bundle 登记的是 infer 用的类型
        out, agree, clash, none = {}, 0, [], []
        for a in externals:
            if self._relocated(a):
                out[a] = self._relocated(a)
                continue
            slots = by_slot.get(a, ())
            mine = by_class.get(a) or self.pairs.get(a) or (next(iter(slots)) if len(slots) == 1 else None) or self.data.get(a)
            mine = rebase(mine)
            theirs = resolve(a)
            twin = rebase(self.ctx.twin(self.bundle).target(a))        # 近亲同一位置引用的：两边不一致时由它定，都没有时用它的
            if twin and (not mine or twin == theirs != mine and a not in by_class):
                mine = twin
            if not force and not self.used(a) and (mine != theirs or not mine):            # 只有停用的旧代码在用：分不清的函数指到 panic，万一走到能看见
                to = self.k13.symbols["_panic"] if self.is_code(a) else mine or theirs or manual.get(a)
                if to:
                    out[a] = to
                else:
                    none.append(a)
                continue
            if mine and theirs and mine not in (theirs, twin) and a not in by_class and len(slots) != 1:        # 按类名、按虚表槽对上的，比按引用处的代码猜的准
                clash.append((a, mine, theirs))
            elif mine and mine == theirs:
                agree += 1
            if twin and (manual.get(a) or mine) not in (twin, None):
                self.against[a] = manual.get(a) or mine, twin
            if a in manual:
                out[a] = manual[a]
            elif mine:
                out[a] = mine
            elif not mine and not theirs:
                none.append(a)
        return out, agree, [c for c in clash if c[0] not in PORT.MANUAL], [a for a in none if a not in PORT.MANUAL]

    def _relocated(self, a):
        """先搬的 kext 里的旧地址 → 新地址。"""
        to = self.moved["addresses"].get(a)
        return to or next((p["new"] + a - p["old"] for p in self.moved["layout"] if p["old"] <= a < p["old"] + p["size"]), None)

    def rebase(self, to, kernel):
        """原版新内核地址 → 扩容后的：kc_expand 把 __PRELINK_TEXT 整段下移了。"""
        was, now = (next(x for x in k.segs if x["name"] == "__PRELINK_TEXT") for k in (self.k13.kernel, kernel))
        return to + now["vm"] - was["vm"] if to and was["vm"] <= to < was["vm"] + was["vs"] else to

    # ---- 搬之后
    def _trampolines(self, move, put, allocate):
        """新偏移放不进原指令的：替代指令放到空的代码区，原处跳过去、做完跳回下一条。"""
        sites = [r for r in self.plan if r.tramp and r.new is None and r.address in self.live]
        if not sites:
            return 0
        at = allocate(sum(4 * len(r.tramp) + 4 for r in sites), True)
        for r in sites:
            pc, back = move(r.address), at + 4 * len(r.tramp)
            put(at, struct.pack(f"<{len(r.tramp) + 1}I", *r.tramp, isa.b(back, pc + 4)))
            put(pc, struct.pack("<I", isa.b(pc, at)))
            at = back + 4
        return len(sites)

    def _calls_after(self, kernel, move, put, allocate):
        """CALL_AFTER：原来的 bl 改成跳到一小段，先做原来的，再对同一个对象调新基类的虚函数。"""
        sites = {a: x for a, x in PORT.CALL_AFTER.items() if a in self.live}
        for site, (reg, slot) in sites.items():
            pc = move(site)
            word = struct.unpack("<I", kernel.read(pc, 4))[0]
            if word >> 26 != 0x25 or not 19 <= reg <= 28:
                raise ValueError(f"{site:#x}: 不是 bl，或 x{reg} 过了调用就不在了")
            at = allocate(32, True)
            put(at, struct.pack("<8I", 0xa9bf7bfd, 0x910003fd, isa.bl(at + 8, isa.branch_target(word, pc)),       # stp x29, x30, [sp, #-16]!; mov x29, sp; bl 原来的
                                0xaa0003e0 | reg << 16, 0xf9400008, 0xf9400108 | slot << 10,                      # mov x0, x<reg>; ldr x8, [x0]; ldr x8, [x8, #槽]
                                0xa8c17bfd, 0xd61f0100))                                                          # ldp x29, x30, [sp], #16; br x8
            put(pc, struct.pack("<I", isa.bl(pc, at)))
        return len(sites)

    def _hooks(self, move, put, allocate):
        hooks = PORT.HOOKS.get(self.bundle, {})
        for site, (words, size) in hooks.items():
            buffer = allocate(size, "data")
            put(buffer, b"\xff" * size)                                                    # 全零的话后面的 kext 会当成空地
            at, code = allocate(sum(8 if isinstance(x, tuple) else 4 for x in words) + 4, True), b""
            for x in words:
                code += isa.address(at + len(code), buffer, x[1]) if isinstance(x, tuple) else struct.pack("<I", x)
            put(at, code + struct.pack("<I", isa.b(at + len(code), move(site) + 4)))
            put(move(site), struct.pack("<I", isa.b(move(site), at)))
        return len(hooks)

    def _interfaces(self, kernel, move, put, allocate, added):
        """写附加虚表和转接代码，构造函数填主虚表指针的地方跟着填上它们。返回 {类: 填的处数}。"""
        out = {}
        for name, tables in self.embedded.items():
            address = lambda x: move(x[1]) if x[0] == "own" else self.rebase(x[1], kernel)
            thunks = [(at, x[1]) for at, t in tables.items() for x in t if x[0] == "thunk"]
            code, ready = allocate(8 * len(thunks), True), {}
            for i, (at, x) in enumerate(thunks):
                put(code + 8 * i, struct.pack("<2I", 0xd1000000 | at << 10, isa.b(code + 8 * i + 4, address(x))))
                ready[at, x] = code + 8 * i
            heads = {}
            for at, table in tables.items():
                heads[at] = allocate(16 + 8 * len(table)) + 16
                put(heads[at] - 16, struct.pack(f"<{2 + len(table)}Q", (1 << 64) - at, 0, *(ready[at, x[1]] if x[0] == "thunk" else address(x) for x in table)))
                added += range(heads[at], heads[at] + 8 * len(table), 8)
            vt, out[name] = self.reg.info12[name]["vt"], 0
            for a in sorted(self.live):
                if not self.code.contains(a + 4) or isa.address_target(self.code.word(a), self.code.word(a + 4), a) not in (vt, vt + 16):
                    continue
                reg = self.code.word(a) & 31
                site = next((x for x in range(a + 8, a + 28, 4) if self.code.word(x) & 0xfffffc1f == 0xf9000000 | reg), None)      # str x<reg>, [对象]
                if site is None:
                    raise ValueError(f"{a:#x}: {name} 的虚表地址没有填进对象")
                this = self.code.word(site) >> 5 & 31
                here = allocate(4 * (2 + 3 * len(heads)), True)
                put(here, struct.pack("<I", self.code.word(site)))
                for i, (at, head) in enumerate(heads.items()):
                    put(here + 4 + 12 * i, isa.address(here + 4 + 12 * i, head, 17) + struct.pack("<I", 0xf9000000 | at // 8 << 10 | this << 5 | 17))
                end = here + 4 + 12 * len(heads)
                put(end, struct.pack("<I", isa.b(end, move(site) + 4)))
                put(move(site), struct.pack("<I", isa.b(move(site), here)))
                out[name] += 1
            if not out[name]:
                raise ValueError(f"{name}: 没找到填虚表的构造函数")
        return out

    def finish(self, kernel, layout, allocate):
        """在搬好的内核上改：返回 (新数据, 说明)。allocate(字节数, 要不要可执行) 找一块空地，默认在只读数据区。"""
        def move(va):
            p = next((p for p in layout if p["old"] <= va < p["old"] + p["size"]), None)
            if p is None:
                if self._relocated(va):
                    return self._relocated(va)
                raise ValueError(f"{va:#x} 不在搬过去的段里")
            return p["new"] + va - p["old"]
        data, added, moved = bytearray(kernel.data), [], {}
        put = lambda va, raw: data.__setitem__(slice(kernel.offset(va, len(raw)), kernel.offset(va, len(raw)) + len(raw)), raw)
        for name, table in self.tables.items():
            vt, n = self.reg.info12[name]["vt"], self.reg.info12[name]["n"]
            raw = struct.pack(f"<{len(table)}Q", *(move(x) if kind == "own" else x for kind, x in table))
            if len(table) == n:
                put(move(vt) + 16, raw)
                continue
            at = allocate(16 + len(raw))
            put(at, bytes(16) + raw)
            added += range(at + 16, at + 16 + len(raw), 8)
            moved[vt], moved[vt + 16] = at, at + 16
        targets = {**self.redirect, **moved}
        for site, target in self.calls.items():
            word = struct.unpack("<I", kernel.read(move(site), 4))[0]
            put(move(site), struct.pack("<I", (isa.bl if word >> 31 else isa.b)(move(site), self.redirect[target])))
        for site, to in self.direct.items():
            word = struct.unpack("<I", kernel.read(move(site), 4))[0]
            if word & 0xffdffc1f != 0xd61f0000:
                raise ValueError(f"{site:#x}: 不是 blr/br")
            to = move(to[1]) if isinstance(to, tuple) else self.rebase(to, kernel)
            put(move(site), struct.pack("<I", (isa.bl if word & 0x200000 else isa.b)(move(site), to)))
        refs = 0
        for a, t in self.addresses:
            if t in targets:
                put(move(a), isa.address(move(a), targets[t], self.code.word(a) & 31))
                refs += 1
        tramps = self._trampolines(move, put, allocate) + self._hooks(move, put, allocate)
        after = self._calls_after(kernel, move, put, allocate)
        interfaces = self._interfaces(kernel, move, put, allocate, added)
        stopped = self._stop_registering(move, put)
        sizes = self._resize_views(move, put)
        flagged = self._flag_views(move, put)
        if added:
            add_slots(kernel, data, added)
        self.moved["layout"] += layout
        self.moved["addresses"].update(moved)
        return bytes(data), dict(tables={n: len(t) for n, t in self.tables.items()}, own_slots={n: sum(x[0] == "own" for x in t) for n, t in self.tables.items()},
                                 moved={hex(a): hex(b) for a, b in moved.items()}, calls=len(self.calls), direct=len(self.direct), tramps=tramps, after=after, interfaces=interfaces, refs=refs, stopped=stopped, sizes=sizes, flagged=flagged, edits=len(self.edits()))

    def _stop_registering(self, move, put):
        """旧类的注册/清理函数换成直接返回，否则同名类注册两次。一个函数里混着自己的类就拆不开，报错。"""
        gone, keep = ({self.reg.info12[n]["meta"] for n in names} for names in (self.replaced, self.classes))
        ret, out = next(a for a in sorted(self.live) if self.code.word(a) == RET), []
        for section in ("__mod_init_func", "__mod_term_func"):
            base, functions = self._words(section)
            for i, f in enumerate(functions):
                used = self._registers(f)
                if used & gone and used & keep:
                    raise ValueError(f"{f:#x}: 同一个函数既注册旧类又注册自己的类")
                if used & gone:
                    put(move(base + 8 * i), struct.pack("<Q", move(ret)))
                    out.append(hex(f))
        return out

    def _flag_views(self, move, put):
        """给缺标志位的 view 补上（PORT.KALLOC_FLAGS），返回补了几个。缺的话新内核启动时 panic：
        kalloc_type_view(…) from kext() hasn't been rebuilt with required xnu headers。"""
        count, need = 0, PORT.KALLOC_FLAGS
        for section, step, at in (("__kalloc_type", 0x40, 0x28), ("__kalloc_var", 0x50, 0x48)):
            base, words = self._words(section)
            for view in range(0, 8 * len(words), step):
                flags = words[(view + at) // 8] & 0xffffffff
                if flags & need != need:
                    put(move(base + view) + at, struct.pack("<I", flags | need))
                    count += 1
        return count

    def _resize_views(self, move, put):
        """kalloc_type_view（0x40 字节：名字串在 +0x10，大小在 +0x2c）。"""
        base, words = self._words("__kalloc_type")
        out = {}
        for at in range(0, len(words), 8):
            name = self.k12.kernel.read(words[at + 2], 160).split(b"\0")[0].decode().removeprefix("site.")
            size = rewrite.new_size(self.reg, name) if name in self.classes else None
            old = words[at + 5] >> 32
            if size and size != old:
                if old != self.reg.size12(name):
                    raise ValueError(f"{name}: kalloc_type 里的大小 {old:#x} 与类大小 {self.reg.size12(name):#x} 不同")
                put(move(base + 8 * at) + 0x2c, struct.pack("<I", size))
                out[name] = [hex(old), hex(size)]
        return out


def leftovers(carry, kernel, layout):
    """复核：还会执行的代码里不该再有指向旧类的引用。返回剩下的旧地址。"""
    spans = {a: next(p["new"] + a - p["old"] for p in layout if p["old"] <= a < p["old"] + p["size"]) for a in carry.redirect}
    back = {b: a for a, b in spans.items()}
    left = set()
    for p in layout:
        if p["kind"] != "code":
            continue
        w = np.frombuffer(kernel.read(p["new"], p["size"] & ~3), "<u4").tolist()
        for i, word in enumerate(w):
            old = p["old"] + 4 * i
            if old not in carry.live:
                continue
            pc = p["new"] + 4 * i
            t = isa.branch_target(word, pc)
            if t is None and i + 1 < len(w):
                t = isa.address_target(word, w[i + 1], pc)
            if t in back:
                left.add((old, back[t]))
    return sorted(left)
