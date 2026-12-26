"""同源对照：要搬的驱动在新内核里有同族近亲（PORT.SAME_AS，例如 A8X 的 AppleH7GADBE0 对 A8 的 AppleH7ADBE0）时，把配上的函数逐条对齐，
直接读近亲怎么写。用在三处：基类字段的位移（layouts 的投票）、基类虚表的槽号（Registry 的锚点）、接收者推不出的虚调用（rewrite）；
改写完再拿它核对一遍（disagreements）。

偏移一大，编译器就把 add/ldr 的立即数换成 mov + 寄存器偏移，两边指令条数不同会对不齐；canon 先把这两种写法统一；
先加整页再带零头访问的也合成一个偏移（不然整页那条会被当成字段）。
"""
from collections import Counter, defaultdict
from functools import lru_cache

import numpy as np

from patches.lib.epitaxy import native
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.rewrite_isa import decode

PORT = port.current()
UIMM = 1 << 24


def written(d):
    """指令写的通用寄存器。"""
    if d[0] == "mem":
        return {r for r in (d[2], d[3]) if isinstance(r, int)} if d[1] else set()
    if d[0] == "other":
        return d[1]
    return {d[1]} if d[0] in ("addi", "addr", "movz", "movn", "movk", "movr", "adrp", "adr") else set()


def canon(words, address):
    """→ (统一写法后的指令, [原下标], {新下标: 真正的偏移}, {新下标: 在它之前被省掉的 mov 写过的寄存器})。"""
    words = np.asarray(words).tolist()
    constant, pages, out, offsets, used = {}, {}, {}, {}, set()                    # constant：寄存器 → (值, 装它的指令下标)
    for i, x in enumerate(words):
        d = decode(x, address + 4 * i)
        rm = value = None
        if d[0] == "addr" and not d[4] and not d[5] and not (x >> 10) & 0x3f and d[2] != 31:
            rm = d[3] if d[3] in constant else None
            if rm is not None:
                value, new = constant[rm][0], 0x91000000 | d[2] << 5 | d[1]
        elif d[0] == "mem" and d[7] == "reg" and d[5] in constant:
            rm = d[5]
            value, new = constant[rm][0] * (d[6] if x >> 12 & 1 else 1), (x & 0xffc003ff) | UIMM
        elif d[0] == "mem" and d[7] == "imm9" and (x >> 10) & 3 == 0:                        # ldur/stur 与 ldr/str 同等看待
            value, new = d[5], (x & 0xffc003ff) | UIMM
        if d[0] == "mem" and d[4] in pages and d[7] in ("uimm", "imm9", "pair") and (d[7] != "imm9" or (x >> 10) & 3 == 0):
            base, page, where = pages[d[4]]                                                   # add xD, xN, #整页; ldr [xD, #零头]：合成一个偏移
            value, new = page + d[5], ((x if value is None else new) & ~0x3e0) | base << 5
            used.add(where)
        elif d[0] == "addi" and not d[4] and not d[5] and not x >> 22 & 1 and d[2] in pages:
            base, page, where = pages[d[2]]
            value, new = page + d[3], 0x91000000 | base << 5 | d[1]
            used.add(where)
        if value is not None:
            out[i], offsets[i] = new, value
            if rm is not None:
                used |= constant[rm][1]
        for r in written(d):
            pages = {k: v for k, v in pages.items() if k != r and v[0] != r}
        if d[0] in ("bl", "blr"):
            pages = {k: v for k, v in pages.items() if k > 18 and v[0] > 18}
        if d[0] == "addi" and not d[4] and not d[5] and x >> 22 & 1 and d[2] != 31 and d[1] != d[2]:
            pages[d[1]] = d[2], d[3], i
        if d[0] == "movz":
            constant[d[1]] = d[2], {i}
        elif d[0] == "movk" and d[1] in constant:
            old, at = constant[d[1]]
            constant[d[1]] = old & ~(0xffff << 16 * d[3]) | d[2] << 16 * d[3], at | {i}
        else:
            for r in written(d):
                constant.pop(r, None)
        if d[0] in ("bl", "blr"):
            constant = {r: v for r, v in constant.items() if r > 18}
    keep, killed, pending = [], {}, set()
    for i, x in enumerate(words):
        if i in used:
            pending |= written(decode(x, address + 4 * i))
            continue
        if pending:
            killed[len(keep)], pending = pending, set()
        keep.append(i)
    return np.array([out.get(i, words[i]) for i in keep], np.uint32), keep, {n: offsets[i] for n, i in enumerate(keep) if i in offsets}, killed


def access(x, address, offset):
    """统一写法后的一条指令：(种类, 基址寄存器, 偏移, 宽度)；不是访存/取成员地址返回 None。"""
    d = decode(x, address)
    if d[0] == "mem" and d[7] in ("uimm", "imm9", "pair") and d[4] not in (None, 31):
        return "m", d[4], d[5] if offset is None else offset, d[6] * (2 if d[7] == "pair" else 1)
    if d[0] == "addi" and not d[4] and not d[5] and d[2] != 31:
        return "a", d[2], d[3] if offset is None else offset, 1
    return None


def pointed(image, address):
    """函数里每条指令指到的地址：{下标: (目标, …)}。bl 是真正的目标（穿过桩）；adrp 开头的是数据地址，经它装指针的再给出指针的内容。"""
    pages, out = {}, {}
    for i, x in enumerate(image.body(address).tolist()):
        d = decode(x, address + 4 * i)
        if d[0] == "bl":
            out[i] = (image.resolve(d[1]) or d[1],)
        elif d[0] == "addi" and not d[4] and not d[5] and d[2] in pages:
            out[i] = (pages[d[2]] + d[3],)
        elif d[0] == "mem" and d[7] == "uimm" and d[4] in pages:
            at = pages[d[4]] + d[5]
            inside = image.read(at, 8) if d[1] and d[6] == 8 else b""
            value = int.from_bytes(inside, "little") if len(inside) == 8 else 0
            out[i] = (at, value) if value >> 32 == 0xfffffff0 else (at,)
        for r in written(d):
            pages.pop(r, None)
        if d[0] in ("adrp", "adr"):
            pages[d[1]] = d[2]
        elif d[0] in ("bl", "blr"):
            pages = {r: v for r, v in pages.items() if r > 18}
    return out


def aligned(old, new, f, g):
    """一对函数 → ({旧地址: (新地址, 种类, 旧偏移, 新偏移, 宽度)}, [(旧目标, 新目标)], 对得上的比例)；前一份只收两边都是访存或都是取成员地址的位置。"""
    wa, pa, oa, _ = canon(old.body(f), f)
    wb, pb, ob, _ = canon(new.body(g), g)
    if not len(wa) or not len(wb):
        return {}, [], 0
    out, same, refs, ta, tb = {}, 0, [], pointed(old, f), pointed(new, g)
    for i, j, n in native.matching_blocks(native.tokens(wa), native.tokens(wb)):
        same += n
        for k in range(n):
            a, b = f + 4 * pa[i + k], g + 4 * pb[j + k]
            x, y = access(int(wa[i + k]), a, oa.get(i + k)), access(int(wb[j + k]), b, ob.get(j + k))
            refs += zip(ta.get(pa[i + k], ()), tb.get(pb[j + k], ()))
            if x and y and x[0] == y[0]:
                out[a] = b, x[0], x[2], y[2], x[3]
    return out, refs, same / max(len(wa), len(wb))


class Twin:
    """一个 kext 与它在新内核里的近亲。sites：{旧地址: (新地址, 种类, 旧偏移, 新偏移, 宽度)}，只收大半指令对得上的函数。"""

    def __init__(self, ctx, bundle, floor=0.6):
        from patches.lib.epitaxy.classes import harvest
        from patches.lib.epitaxy.classes.witness import witness
        self.sites, self._refs, home, kernel, self.native = {}, defaultdict(Counter), PORT.SAME_AS.get(bundle), ctx.k13, None
        if home not in ctx.k13.kexts:
            self.native, home = witness(), PORT.NATIVE_AS.get(bundle, bundle)
            if not self.native or home not in self.native.kernel.kexts:
                self.native = None
                return
            kernel = self.native.kernel
        old, new = harvest.view(ctx.k12), self.native.image if self.native else harvest.view(ctx.k13)
        here, there = ([(lo, lo + len(raw)) for lo, raw in k.code(b)] for k, b in ((ctx.k12, bundle), (kernel, home)))
        inside = lambda a, spans: any(lo <= a < hi for lo, hi in spans)
        for f, g in (self.native.pairs if self.native else all_pairs()).items():
            if inside(f, here) and inside(g, there):
                found, refs, share = aligned(old, new, f, g)
                if share >= floor:
                    self.sites.update(found)
                    for a, b in refs:
                        b = self.native.across.get(b) if self.native else b
                        if b:
                            self._refs[a][b] += 1

    def target(self, address):
        """近亲在同样的位置引用的外部地址；说法占不到九成的不算。"""
        votes = self._refs.get(address)
        to, n = votes.most_common(1)[0] if votes else (None, 0)
        return to if votes and n >= 0.9 * sum(votes.values()) else None

    def slot(self, address):
        """旧地址这条取虚函数的 ldr 在近亲里取的偏移。"""
        site = self.sites.get(address)
        return site[3] if site and site[1] == "m" and site[4] == 8 else None


@lru_cache(maxsize=1)
def all_pairs():
    import json
    from patches.lib.epitaxy.classes import harvest
    return {int(a): b for a, b in json.loads(harvest.ALL.read_text()).items()}


def disagreements(reg, twin, plan):
    """改写结果与近亲不同的地方：[(旧地址, 新地址, 种类, 旧偏移, 改成的, 近亲的)]。只比基类（两边都有）的虚槽和字段；自己的类两边本来就不同。"""
    out, checked = [], 0
    for r in plan:
        site = twin.sites.get(r.address)
        if not site or site[2] != r.old_off or r.receiver is None or r.receiver.startswith("plain@") or r.kind not in ("vcall", "field"):
            continue
        base = next((c for c in reg.chain(r.receiver) if not reg.ported(c)), None)
        if r.kind == "vcall":
            shared = base and r.old_off < 8 * (reg.n12(base) or 0)
        else:
            shared = base and r.old_off < (reg.size12(base) or 0)
        if shared:
            checked += 1
            if site[3] != r.new_off:
                out.append((r.address, site[0], r.kind, r.old_off, r.new_off, site[3]))
    return out, checked
