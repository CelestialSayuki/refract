"""rewrite 用的类注册表：12/13 两边的类名、继承、实例大小、类虚表，及每个类的 12→13 槽映射与字段重映射表。

- 12：元类对象/名/父/大小取 family.metaclasses12（加 classes.KNOWN_META）；类虚表 = 全段扫到的虚表里，槽 7（getMetaClass，
  `adrp x0; add x0; ret`）返回该元类对象的那个（多个时取槽 0 与槽 7 地址最近的，同一编译单元）。
- 13：内核类用 `__ZTV<名>` 符号；共有 kext 的类用 classes.classes13。实例大小用 classsizes.sizes。
- 移植类（ported）：定义在 18 个 A7 缺失 kext 里，或在按 A 方案整族搬的 kext（ApplePMGR）里。
  它们的 13 虚表是重建的：继承槽走父类映射，新增槽接在父类 13 虚表之后（synth.full_map 同一规则）。
- 保留类（kept，内核/共有 kext 的 13 版本）：槽 <12 不变；IOService 及子类 12–166 一律 +1（synth.ioservice_map）；
  其余槽按 12/13 虚表的槽函数对齐（对应表 + 指纹），锚点之间位移一致的才插值（medium），对不上的不给。
  转发桩（this->成员->vt[o]）两边字节相同的配对不当锚点（内层是 OSObject 子类时 13 的 o 至少 +8），改找唯一的 (成员, o+8) 桩。
- set_kept_map：外部（family_build.kernel_map）给定的基类映射覆盖自己算的，保证改写与重建虚表一致。
"""
import bisect
import struct
from functools import cached_property, lru_cache

from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes import data, layouts
from patches.lib.epitaxy.classes.classes import classes13
from patches.lib.epitaxy.classes.classsizes import sizes
from patches.lib.epitaxy.classes.family import metaclasses12
from patches.lib.epitaxy.classes.inventory import missing_kexts, owner, owner_table
from patches.lib.epitaxy.classes.images import _memo
from patches.lib.epitaxy.classes.maps import known, load_auto
from patches.lib.epitaxy.classes.rewrite_isa import decode
from patches.lib.epitaxy.classes.vharvest import FP, vtables13
from patches.lib.epitaxy.classes.vslots import scan_vtables
from patches.lib.epitaxy.native import SequenceMatcher
from patches.lib.kernel.merged_kc import va_of
from patches.lib.parallel import CORES, fork_map

PORT = port.current()

H, M, L = 2, 1, 0
CONF = {H: "high", M: "medium", L: "low"}


def fix_kept(name, mapping, wrap=lambda j: j):
    """把 KEPT_VSLOTS 盖到自动算出的映射上；别的槽若占了同一个 13 槽则撤掉。"""
    fixed = PORT.KEPT_VSLOTS.get(name)
    if fixed:
        taken = set(fixed.values())
        for i in [i for i, j in mapping.items() if (j[0] if isinstance(j, tuple) else j) in taken and i not in fixed]:
            del mapping[i]
        mapping.update({i: wrap(j) for i, j in fixed.items()})
    return mapping
INF = 1 << 40

def getmeta(kernel, f):
    """getMetaClass 函数 `adrp x0,页; add x0,x0,#低位; ret`（或 `adr x0; nop; ret`）→ 元类对象地址。"""
    try:
        a, b, c = struct.unpack("<3I", kernel.read(f, 12))
    except ValueError:
        return None
    da, db = decode(a, f), decode(b, f + 4)
    if da[0] == "adrp" and da[1] == 0 and db[0] == "addi" and db[1] == 0 and db[2] == 0 and not db[4] and c == 0xd65f03c0:
        return da[2] + db[3]
    if a & 0x9f00001f == 0x10000000 and b == 0xd503201f and c == 0xd65f03c0:          # adr x0; nop; ret（离得近时链接器会换成这样）
        return isa.adr_target(a, f)
    if a & 0xffc003ff == 0xd10003ff:                                                 # 不带优化：sub sp; str x0,[sp,#8]; 取地址; add sp; ret
        try:
            words = struct.unpack("<8I", kernel.read(f, 32))
        except ValueError:
            return None
        body = [x for x in words[:words.index(0xd65f03c0)] if x != 0xd503201f] if 0xd65f03c0 in words else []
        if len(body) in (4, 5) and body[1] & 0xffc003ff == 0xf90003e0 and body[-1] & 0xffc003ff == 0x910003ff:
            at = f + 4 * words.index(body[2])
            if len(body) == 4:
                return isa.adr_target(body[2], at) if body[2] & 31 == 0 else None
            return isa.address_target(body[2], body[3], at)
    return None


def _demangle_class(sym):
    """__ZTV9IOService → IOService（只认简单名，不认 N…E 嵌套）。"""
    s = sym[5:]
    i = 0
    while i < len(s) and s[i].isdigit():
        i += 1
    if not i:
        return None
    n = int(s[:i])
    return s[i:i + n] if len(s) == i + n else None


@lru_cache(maxsize=None)
def _forwarder(kernel, f):
    try:
        raw = kernel.read(f, 24)
    except ValueError:
        return None
    ws = struct.unpack("<6I", raw)
    ds = [decode(w, f + 4 * k) for k, w in enumerate(ws)]
    k = 0
    d = ds[k]
    if d[0] != "mem" or not d[1] or d[7] != "uimm" or d[6] != 8 or d[4] != 0 or d[2] != 0:
        return None
    m = d[5]
    k += 1
    if ds[k][0] == "cbz" and ds[k][1] == 0:
        k += 1
    d = ds[k]
    if d[0] != "mem" or not d[1] or d[7] != "uimm" or d[6] != 8 or d[4] != 0 or d[5] != 0:
        return None
    vt = d[2]
    d = ds[k + 1]
    if d[0] != "mem" or not d[1] or d[7] != "uimm" or d[6] != 8 or d[4] != vt:
        return None
    t = ds[k + 2]
    if t[0] != "br" or t[1] != d[2]:
        return None
    return m, d[5]


@lru_cache(maxsize=None)
def vcall_offsets(kernel, f):
    """函数体里「取虚表再按偏移取槽」的偏移序列（字节，≥0x60）：`ldr xA,[xB]; …; ldr xC,[xA,#o]`。
    扫到第一个 ret/br/b 且没有更靠后的条件分支目标为止，最多 96 条。"""
    try:
        ws = struct.unpack("<96I", kernel.read(f, 96 * 4))
    except ValueError:
        return ()
    out, far = [], 0
    for k, w in enumerate(ws):
        if (w & 0xffc00000) == 0xf9400000:
            imm, rn, rt = ((w >> 10) & 0xfff) * 8, (w >> 5) & 31, w & 31
            if imm >= 0x60 and any((x & 0xffc00000) == 0xf9400000 and not (x >> 10) & 0xfff
                                   and (x & 31) == rn for x in ws[max(0, k - 6):k]):
                out.append(imm)
        if (w & 0xff000010) == 0x54000000:                       # b.cond
            off = (w >> 5) & 0x7ffff
            far = max(far, k + (off - (1 << 19) if off & (1 << 18) else off))
        elif (w & 0x7e000000) == 0x34000000:                     # cbz/cbnz/tbz/tbnz（tbz 位 0x36）
            off = (w >> 5) & 0x7ffff
            far = max(far, k + (off - (1 << 19) if off & (1 << 18) else off))
        elif (w & 0xfffffc1f) in (0xd61f0000, 0xd65f0000) or (w & 0xfc000000) == 0x14000000:
            if k >= far:
                break
    return tuple(out)


def forwarder(kernel, f):
    """f 是转发桩 `ldr x0,[x0,#m]; (cbz x0,..;) ldr xV,[x0]; ldr xN,[xV,#o]; br xN` 时返回 (m, o)。"""
    return _forwarder(kernel, f) if f else None


class Registry:
    def __init__(self, k12, k13, ported_extra=(), kept_extra=()):
        self.k12, self.k13, self._slots12 = k12, k13, {}
        self.fp12, self.fp13 = FP(k12), FP(k13)
        self.pairs = dict(load_auto())
        self.pairs.update(known())
        if PORT.SPLIT_OLD:                                 # 两边都导出的符号：名字比什么都准
            self.pairs.update({a: k13.symbols[n] for n, a in k12.symbols.items() if n in k13.symbols})
        self.paired13 = set(self.pairs.values())
        ranges = owner_table(k12)
        self.ranges = ranges
        self.missing = set(missing_kexts(k12, k13))
        meta = metaclasses12(k12)
        self.meta12 = {}                                   # 元类对象 → 类名
        self.info12 = {}                                   # 类名 → dict(meta, super, size, owner, vt, n)
        for address, m in meta.items():
            if not m["name"]:
                continue
            self.meta12[address] = m["name"]
            self.info12[m["name"]] = dict(meta=address, super=m["super"], size=m["size"], owner=owner(ranges, m["site"]),
                                          vt=None, n=None)
        for address, name in PORT.KNOWN_META.items():
            self.meta12.setdefault(address, name)
        # 类虚表：getMetaClass 槽
        self.vts12 = scan_vtables(k12)
        best = {}
        for start, n in self.vts12.items():
            if n < 13:
                continue
            slots = data.slot_targets(k12.kernel, start, 8)
            m = getmeta(k12.kernel, slots[7])
            name = self.meta12.get(m)
            if not name:
                continue
            score = abs(slots[0] - slots[7])
            if name not in best or score < best[name][0]:
                best[name] = (score, start, n, m)
        for name, (_, start, n, m) in best.items():
            info = self.info12.setdefault(name, dict(meta=None, super=None, size=None, owner="kernel", vt=None, n=None))
            info["vt"], info["n"] = start, n
            if info["meta"] is not None:                    # 同一个类有两份构造代码时会认到没人调用的那份，以 getMetaClass 返回的为准
                info["meta"] = m
        if PORT.SPLIT_OLD:                                 # 上面没认出来的内核类：导出的虚表符号
            for symbol, address in k12.symbols.items():
                name = _demangle_class(symbol) if symbol.startswith("__ZTV") and not symbol.startswith("__ZTVN") else None
                info = self.info12.get(name)
                if info and not info["vt"] and address in self.vts12:
                    info["vt"], info["n"] = address, self.vts12[address]
            self._drop_stale()
        # 虚拟 kext（images.VIRTUAL）：元类在原宿主 kext 的初始化里登记，归属要按虚表槽函数落在哪段代码算，否则引擎当它是别人的保留类，
        # 自有虚槽调用不跟着重建的虚表移位（看门狗 17 处调用全差一格）
        virtual_owned = set()
        for name, info in self.info12.items():
            if info["vt"]:
                f7 = data.slot_targets(k12.kernel, info["vt"], 8)[7]
                for bundle, v in PORT.VIRTUAL.items():
                    if v["lo"] <= f7 < v["hi"]:
                        info["owner"] = bundle
                        virtual_owned.add(name)
        self.vt_name12 = {v["vt"]: name for name, v in self.info12.items() if v["vt"]}
        for name, info in self.info12.items():
            info["parent"] = self.meta12.get(info["super"])
        self.ported_extra, self.kept_extra = set(ported_extra) | virtual_owned, set(kept_extra)
        # 13
        sym = k13.symbols
        self.names13 = k13.names()
        self.vt13k = {}
        for s, address in sym.items():
            if s.startswith("__ZTV") and not s.startswith("__ZTVN"):
                name = _demangle_class(s)
                if name:
                    n = 0
                    while n < 1024:
                        v = struct.unpack("<Q", k13.kernel.read(address + 16 + 8 * n, 8))[0]
                        if v < 0xfffffff000000000:
                            break
                        n += 1
                    self.vt13k[name] = (address + 16, n)
        self._new_side()
        self._maps = {}
        self._chains = {}
        self._ported, self._heirs, self._vt = {}, {}, {}
        self.overrides = {}

    def _drop_stale(self):
        """合成过的内核里，抽象类的虚表没人用、上次没重建，留着再上一代的样子：继承来的函数跟父类多数对不上槽。当没有虚表。"""
        def up(name):
            parent = self.meta12.get(self.info12[name]["super"])
            return parent if parent in self.info12 else None

        def depth(name):
            n = 0
            while name and n < 24:
                name, n = up(name), n + 1
            return n
        for name in sorted(self.info12, key=lambda x: (depth(x), x)):
            info, parent = self.info12[name], up(name)
            while parent and not self.info12[parent]["vt"]:
                parent = up(parent)
            if not info["vt"] or not parent or info["owner"] not in self.missing:
                continue
            above, mine = self.vt12(parent)[1], self.vt12(name)[1]
            at = {f: i for i, f in enumerate(above) if f not in above[:i]}
            moved = [i != at[f] for i, f in enumerate(mine) if f in at and above.count(f) == 1 and at[f] >= 12]      # 前 12 个是 OSObject 的，哪一代都一样
            if sum(moved) * 2 > len(moved):
                info["vt"] = info["n"] = None

    # ---- 基本查询
    def parent(self, name):
        info = self.info12.get(name)
        return info and info.get("parent")

    def chain(self, name):
        """name 及其祖先，由近到远。调用方不要改返回的列表。"""
        out = self._chains.get(name)
        if out is None:
            out, up = [], name
            while up and len(out) < 24:
                out.append(up)
                up = self.parent(up)
            self._chains[name] = out
        return out

    def derives(self, name, base):
        return base in self.chain(name)

    def lca(self, a, b):
        if a == b:
            return a
        if a is None or b is None:
            return None
        ca = self.chain(a)
        cb = set(self.chain(b))
        for x in ca:
            if x in cb:
                return x
        return None

    def ported(self, name):
        out = self._ported.get(name)
        if out is None:
            out = self._ported[name] = self._is_ported(name)
        return out

    def _heirs_of(self, base):
        """搬过来的类里 base 的子类，有虚表、近亲里也有同名类的。"""
        if base not in self._heirs:
            self._heirs[base] = [n for n in self.info12 if self.ported(n) and self.derives(n, base) and self.vt12(n) and self.twin(n)]
        return self._heirs[base]

    def _is_ported(self, name):
        if name in self.kept_extra or name in PORT.KEPT_IN:
            return False
        if name in self.ported_extra:
            return True
        info = self.info12.get(name)
        return bool(info) and (info["owner"] in self.missing or info["owner"] in PORT.A_FAMILIES)

    def size12(self, name):
        info = self.info12.get(name)
        return info and info["size"]

    def size13(self, name):
        if "size" not in self._new:
            s = {}
            for bundle in self.k13.kexts:
                c = self.k13.code(bundle)
                if c:
                    s.update(sizes(self.k13, PORT.CTOR13, c, self.k13.stub_target))
            s.update(sizes(self.k13, PORT.CTOR13, [self.k13.kernel_text()]))
            self._new["size"] = s
        return self._new["size"].get(PORT.RENAMED.get(name, name))

    def vt12(self, name):
        info = self.info12.get(name)
        if not info or not info["vt"]:
            return None
        key = info["vt"], info["n"]
        slots = self._slots12.get(key)
        if slots is None:
            slots = self._slots12[key] = data.slot_targets(self.k12.kernel, *key)
        return key[0], slots[:]                                   # 给副本：调用方可以改

    def vt13(self, name):
        """(slot0 地址, 槽列表)；内核类按符号，共有 kext 的类按 classes13。"""
        info = self.info12.get(name)
        name = PORT.RENAMED.get(name, name)
        if name in self.vt13k:
            start, n = self.vt13k[name]
            return start, list(struct.unpack(f"<{n}Q", self.k13.kernel.read(start, 8 * n)))
        return self._vt13_in(info and PORT.KEPT_IN.get(name, info["owner"]), name)

    def twin(self, name):
        """要搬的类在新内核近亲 kext（SAME_AS）里的同名类的虚表。"""
        info = self.info12.get(name)
        return self._vt13_in(info and PORT.SAME_AS.get(info["owner"]), name)

    def _witness(self, base):
        """近亲作证的基类槽号 {旧槽: 新槽}：子类自己实现的虚函数，两边配得上、在近亲虚表里只出现一次、各子类说法一致。"""
        old, votes = self.vt12(base)[1], {}
        n13 = len((self.vt13(base) or (0, ()))[1])
        for name in self._heirs_of(base):
            mine, theirs = self.vt12(name)[1], self.twin(name)[1][:n13]
            for i, f in enumerate(mine[:len(old)]):
                g = self.matched.get(f)
                if f != old[i] and g and mine.count(f) == 1 and theirs.count(g) == 1:
                    votes.setdefault(i, set()).add(theirs.index(g))
        return {i: next(iter(js)) for i, js in votes.items() if len(js) == 1}

    @cached_property
    def matched(self):
        """全内核匹配配上的函数，加上收来的对应。"""
        from patches.lib.epitaxy.classes.twin import all_pairs
        return {**all_pairs(), **self.pairs}

    @staticmethod
    def warm12(k12):
        """只看旧内核自己的，同上。"""
        metaclasses12(k12)
        scan_vtables(k12)

    @classmethod
    def warm13(cls, k13):
        """新内核全部类先并行算好。只看新内核自己，不用等函数对应备齐。"""
        self = cls.__new__(cls)
        self.k13 = k13
        self._new_side()
        self._warm13()

    def _new_side(self):
        """只由新内核决定的缓存，挂在内核上，各份 Registry 共用。"""
        self._c13, self._gm13, self._new = (_memo(self.k13.kernel).setdefault(("Registry", n), {}) for n in ("c13", "gm13", "new"))

    def _warm13(self):
        if "warm" in self._new:
            return
        self.size13("")
        bundles = [b for b in self.k13.kexts if self.k13.code(b)]
        if PORT.SPLIT_OLD or PORT.DEEP_NEW:                      # 拆桩、扫元类都是整个内核一次：先算好再 fork
            self._metas13(bundles[0])

        def classes(bundle):
            self._vt13_in(bundle, "")
            return vtables13(self.k13, bundle), self._c13[bundle]
        for bundle, (tables, found) in zip(bundles, fork_map(classes, bundles, cost=lambda b: sum(len(raw) for _, raw in self.k13.code(b)))):
            vtables13.remember(self.k13, tables, bundle)
            self._c13[bundle] = found
        self._new["warm"] = True

    def warm(self):
        """新内核全部类和全部槽号先并行算好；之后 fork 出去的进程直接继承。"""
        self._warm13()
        self.matched
        PORT.settle()                                            # 版本差异表要在这个进程里等：子进程等不了别人开的进程
        names = sorted(self.info12, key=lambda n: (len(self.chain(n)), n))
        parts = [names[i::4 * CORES] for i in range(4 * CORES)]
        for part, maps in zip(parts, fork_map(lambda part: [self.slot_map(n) for n in part], parts)):
            self._maps.update(zip(part, maps))
        return self

    def _vt13_in(self, bundle, name):
        if not bundle or bundle == "kernel" or bundle not in self.k13.kexts:
            return None
        if bundle not in self._c13:
            try:
                self._c13[bundle] = classes13(self.k13, bundle)
            except Exception:                                    # noqa: BLE001 —— 13 侧解析失败只影响该 kext 的类
                self._c13[bundle] = {}
            if PORT.SPLIT_OLD or PORT.DEEP_NEW:                  # 认不全的（未优化编译）：用旧侧那套更全的认法补
                for n, m in self._metas13(bundle).items():
                    self._c13[bundle].setdefault(n, m)
        e = self._c13[bundle].get(name)
        if not e:
            return None
        if not e.get("vtable"):                                  # 抽象类没有 alloc：按 getMetaClass 槽认虚表
            if bundle not in self._gm13:
                found = {}
                for start, n in vtables13(self.k13, bundle).items():
                    if n > 12:
                        slot7 = struct.unpack("<Q", self.k13.kernel.read(start + 56, 8))[0]
                        m = getmeta(self.k13.kernel, va_of(slot7) if slot7 < 0xfffffff000000000 else slot7)
                        if m:
                            found.setdefault(m, (start, n))
                self._gm13[bundle] = found
            hit = self._gm13[bundle].get(e["meta"])
            if not hit:
                return None
            e["vtable"], e["slots"] = hit
        start, n = e["vtable"], e["slots"]
        slots = struct.unpack(f"<{n}Q", self.k13.kernel.read(start, 8 * n))
        end = next((i for i, v in enumerate(slots) if v >= 0xfffffffffffff000), n)      # 后面紧跟着附加虚表的表头（offset-to-top，负数），不是槽
        return start, [va_of(v) if v < 0xfffffff000000000 else v for v in slots[:end]]

    def _metas13(self, bundle):
        """{类名: dict(meta, super, size)}：新内核当旧内核看（桩先展开），跑 metaclasses12。"""
        from patches.lib.epitaxy.classes.images import Split
        if "split" not in self._new:
            self._new["split"] = Split(PORT.K13_PATH)
        new = self._new["split"]
        if "metas" not in self._new:                             # 一次按所在 kext 分好
            spans = sorted((base, base + len(raw), b) for b in new.kexts for base, raw in new.code(b))
            homes, starts = self._new.setdefault("metas", {}), [s[0] for s in spans]
            for a, m in metaclasses12(new, PORT.CTOR13).items():
                i = bisect.bisect_right(starts, m["site"]) - 1
                if m["name"] and i >= 0 and m["site"] < spans[i][1]:
                    homes.setdefault(spans[i][2], {})[m["name"]] = dict(meta=a, super=m["super"], size=m["size"])
        return {n: dict(m) for n, m in self._new["metas"].get(bundle, {}).items()}

    def n12(self, name):
        info = self.info12.get(name)
        return info["n"] if info and info["vt"] else None

    # ---- 槽映射
    def set_kept_map(self, name, mapping, n12, n13, note="引擎给的基类映射"):
        """用合成引擎（family_build.kernel_map）实际用的基类槽映射替换自己算的，保证改写与重建的虚表一致。"""
        conf = {i: H if (i < 12 or (self.derives(name, "IOService") and i < PORT.IOSERVICE_N12)) else M for i in mapping}
        self.overrides[name] = ({i: (j, conf[i]) for i, j in mapping.items()}, n12, n13, note)
        self._maps = {}

    def slot_map(self, name):
        """(映射 {i12: (i13, 把握)}, 12 槽数, 13 槽数, 说明)；推不出返回 None。"""
        if name in self.overrides:
            return self.overrides[name]
        if name in self._maps:
            return self._maps[name]
        self._maps[name] = None                                  # 防环
        if name in PORT.UNBORN:
            n = self.n12(name)
            self._maps[name] = {i: (i, H) for i in range(n)}, n, n, "没有对象的抽象类，原样搬"
            return self._maps[name]
        result = self._ported_map(name) if self.ported(name) else self._kept_map(name)
        step = not self.ported(name) and PORT.STEPS.get("slots", {}).get(name)
        if step:
            from patches.lib.epitaxy.classes import steps
            mapping = steps.overlay(name, result[0] if result else {}, step, lambda j: (j, H))
            result = mapping, step["n12"], step["n13"], "版本差异表"
        for i in PORT.GONE_SLOTS.get(name, ()) if result else ():
            result[0].pop(i, None)
        self._maps[name] = result
        return result

    def _ported_map(self, name):
        v = self.vt12(name)
        p = self.parent(name)
        if not v:
            return None
        n12 = len(v[1])
        while p is not None and not self.vt12(p) and self.parent(p) is not None:
            p = self.parent(p)                                   # 中间的抽象类 12 里没有虚表（构造被内联）：它们的新增槽并进本类，和 family_build 的抽象链基类处理一致
        if p is None:
            return ({i: (i, H) for i in range(n12)}, n12, n12, "无父类，原样搬")
        pm = self.slot_map(p)
        if pm is None:
            return None
        mp, n12p, n13p, _ = pm
        out = {i: mp[i] for i in range(min(n12, n12p)) if i in mp}
        for i in range(n12p, n12):
            out[i] = (n13p + i - n12p, H)
        return out, n12, n13p + max(0, n12 - n12p), f"重建：父 {p}（12 {n12p} 槽 → 13 {n13p} 槽）+ 新增 {max(0, n12 - n12p)}"

    def _kept_map(self, name):
        v12, v13 = self.vt12(name), self.vt13(name)
        if not v12:
            return None
        shift = PORT.SLOT_SHIFT
        s12 = v12[1]
        n12 = len(s12)
        io = self.derives(name, "IOService")
        osobj = self.derives(name, "OSObject") or io
        if io and name == "IOService":
            n12 = PORT.IOSERVICE_N12
        if v13 is None:
            if io and n12 <= PORT.IOSERVICE_N12:
                return ({i: (i if i < 12 else i + shift, H) for i in range(n12)}, n12, n12 + shift, "IOService 规则（13 虚表未找到）")
            return None
        s13 = v13[1]
        n13 = len(s13)
        anchors = self._anchors(s12, s13)
        out = {}
        for i in range(n12):
            if osobj and i < 12:
                out[i] = (i, H)
            elif io and i < PORT.IOSERVICE_N12:
                out[i] = (i + shift, H)
        conf_anchor = {i: j for i, (j, ok) in anchors.items() if ok}
        for i, j in conf_anchor.items():
            if i not in out and i < n12:
                out[i] = (j, H)
        # 统一 +1：总槽数只多 1 且所有可信锚点（≥12）都是 +1
        high = [j - i for i, j in conf_anchor.items() if i >= 12]
        uniform = osobj and n13 - n12 == shift and high and all(d == shift for d in high)
        if uniform:
            for i in range(12, n12):
                out.setdefault(i, (i + shift, H))
        fix_kept(name, out, lambda j: (j, H))                # 先盖上人工核实的，后面的插值/相似度以它们为锚点
        if PORT.SAME_AS and io:
            for i, j in sorted(self._witness(name).items()):
                if i not in PORT.KEPT_VSLOTS.get(name, ()):
                    out[i] = (j, H)
            keys = sorted(out)                               # 基类插槽不换先后：和两侧都倒过来的不要
            for a, b, c in zip(keys, keys[1:], keys[2:]):
                if a in out and out[a][0] < out[c][0] and not out[a][0] < out[b][0] < out[c][0] and b not in PORT.KEPT_VSLOTS.get(name, ()):
                    del out[b]
        # 锚点间插值（两侧位移相同）
        def interpolate_gaps():
            pts = sorted((i, j - i) for i, (j, _) in out.items())
            keys = [p[0] for p in pts]
            for i in range(n12):
                if i in out:
                    continue
                k = bisect.bisect_left(keys, i)
                lo = pts[k - 1] if k > 0 else None
                hi = pts[k] if k < len(pts) else None
                if lo and hi and lo[1] == hi[1]:
                    out[i] = (i + lo[1], M)
                elif lo and not hi and n13 - n12 == lo[1]:
                    out[i] = (i + lo[1], M)
        interpolate_gaps()
        fwd = self._fill_forwarders(s12, s13, out, n12, n13)
        shifted = self._fill_shifted(s12, s13, out, n12, n13)
        filled = self._fill_by_similarity(name, s12, s13, out, n12, n13)
        interpolate_gaps()                                   # 补完后又多了锚点：两侧位移相同的空档再补一次
        note = "IOService 规则+对齐" if io else "对齐"
        if fwd:
            note += f"（转发桩补 {fwd}）"
        if shifted:
            note += f"（内层虚调用 +1 补 {shifted}）"
        if filled:
            note += f"（相似度补 {filled}）"
        if name in PORT.KEPT_VSLOTS:
            note += f"（人工核实 {len(PORT.KEPT_VSLOTS[name])}）"
        if uniform:
            note += f"（总槽数 +{shift}，统一 +{shift}）"
        return out, n12, n13, note

    def _fill_forwarders(self, s12, s13, out, n12, n13):
        """空着的 12 槽若是转发桩 (成员 m, 内层偏移 o)：在两侧已定槽夹住的 13 区间里找唯一的 (m, o+8) 转发桩，medium。
        依据：内层对象是 OSObject 子类时 13 的槽 ≥12 至少 +1；只在恰好 +1 的桩唯一存在时才配。"""
        filled = 0
        for i in range(12, n12):
            if i in out:
                continue
            a = forwarder(self.k12.kernel, s12[i])
            if not a or a[1] < 0x60:
                continue
            lo = max((out[k][0] for k in out if k < i), default=-1)
            hi = min((out[k][0] for k in out if k > i), default=n13)
            c = [j for j in range(lo + 1, hi) if forwarder(self.k13.kernel, s13[j]) == (a[0], a[1] + 8 * PORT.SLOT_SHIFT)]
            if len(c) == 1:
                out[i] = (c[0], M)
                filled += 1
        return filled

    def _fill_shifted(self, s12, s13, out, n12, n13, floor=0.8):
        """空着的 12 槽函数里有内层虚调用（偏移 ≥0x60）：13 里同骨架、内层偏移整体 +8 的函数才是它
        （内层对象是 OSObject 子类时 13 槽 ≥12 +1）；两侧已定槽夹住的区间里只有一个时配上，medium。"""
        from patches.lib.epitaxy.classes.calls import similarity
        filled = 0
        for i in range(12, n12):
            if i in out:
                continue
            vc = vcall_offsets(self.k12.kernel, s12[i])
            if not vc:
                continue
            want = tuple(o + 8 * PORT.SLOT_SHIFT for o in vc)
            lo = max((out[k][0] for k in out if k < i), default=-1)
            hi = min((out[k][0] for k in out if k > i), default=n13)
            c = [j for j in range(lo + 1, hi) if vcall_offsets(self.k13.kernel, s13[j]) == want
                 and similarity(self.k12, self.k13, s12[i], s13[j]) >= floor]
            if len(c) == 1:
                out[i] = (c[0], M)
                filled += 1
        return filled

    def _fill_by_similarity(self, name, s12, s13, out, n12, n13, floor=0.5, margin=0.1):
        """锚点之间还空着的 12 槽：在对应的 13 区间里按函数骨架相似度单调地配（最高 ≥ floor 且领先第二名 ≥ margin），medium。"""
        from patches.lib.epitaxy.classes.calls import similarity
        filled = 0
        keys = sorted(out)
        i = 0
        while i < n12:
            if i in out:
                i += 1
                continue
            k = bisect.bisect_left(keys, i)
            lo = keys[k - 1] if k > 0 else None
            hi = keys[k] if k < len(keys) else None
            j_lo = out[lo][0] + 1 if lo is not None else 0
            j_hi = out[hi][0] if hi is not None else n13
            gap_end = hi if hi is not None else n12
            last = j_lo - 1
            for ii in range(i, gap_end):
                value = PORT.SPLIT_OLD and self._constant(self.k12, s12[ii])
                if value:                                                  # 只返回常数的空函数彼此都像：看返回的常数、被哪些子类覆盖，区间里唯一才算
                    same = [j for j in range(last + 1, j_hi) if self._constant(self.k13, s13[j]) == value and self._overriders(name, ii, j)]
                    if len(same) == 1:
                        out[ii] = (same[0], M)
                        last = same[0]
                        filled += 1
                    continue
                cands = [(similarity(self.k12, self.k13, s12[ii], s13[j]), j) for j in range(last + 1, j_hi)]
                cands.sort(reverse=True)
                if cands and cands[0][0] >= floor and (len(cands) == 1 or cands[0][0] - cands[1][0] >= margin):
                    out[ii] = (cands[0][1], M)
                    last = cands[0][1]
                    filled += 1
            i = gap_end
        return filled

    @staticmethod
    def _constant(image, f):
        """只返回常数（或什么都不做）的函数：("返回", 常数或 None)；别的返回 None。没优化过的会先把参数存进栈，不算。"""
        value = None
        if f >> 32 != 0xfffffff0:                             # 纯虚函数的空槽
            return None
        for i, x in enumerate(struct.unpack("<12I", image.kernel.read(f, 48))):
            if x == 0xd65f03c0:
                return "返回", value
            d = decode(x, f + 4 * i)
            if d[0] in ("movz", "movn") and d[1] == 0:
                value = d[2]
            elif d[0] == "movk" and d[1] == 0 and value is not None:
                value = value & ~(0xffff << 16 * d[3]) | d[2] << 16 * d[3]
            elif not (d[0] == "addi" and d[1] == d[2] == 31 or d[0] == "mem" and not d[1] and d[4] == 31):
                return None
        return None

    def _overriders(self, base, i, j):
        """搬过来的类与近亲的同名类，对旧槽 i、新槽 j 要么都覆盖了、要么都没覆盖。没有近亲可比就当一致。"""
        old, new = self.vt12(base)[1], self.vt13(base)[1]
        for name in self._heirs_of(base):
            if (self.vt12(name)[1][i] != old[i]) != (self.twin(name)[1][j] != new[j]):
                return False
        return True

    def _anchors(self, s12, s13):
        """槽函数对齐：{i12: (i13, 可信)}。可信 = 对应表命中，或与相邻锚点位移一致。
        转发桩（this->成员->虚函数）两边字节一样时按指纹/对应表会配上，但 13 的内层槽已经 +1（OSObject 子类
        槽 ≥12 至少 +1），所以内层偏移 ≥0x60 且两边相同的转发桩配对不当锚点。"""
        t12 = [("P", self.pairs[x]) if x in self.pairs else ("F", self.fp12(x) or ("?", i)) for i, x in enumerate(s12)]
        t13 = [("P", x) if x in self.paired13 else ("F", self.fp13(x) or ("?", ~i)) for i, x in enumerate(s13)]
        raw = {}
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, t12, t13, autojunk=False).get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    if not PORT.SLOT_SHIFT:
                        raw[i1 + k] = (j1 + k, t12[i1 + k][0] == "P")
                        continue
                    a, b = forwarder(self.k12.kernel, s12[i1 + k]), forwarder(self.k13.kernel, s13[j1 + k])
                    if a and a == b and a[1] >= 0x60:
                        continue
                    vc = vcall_offsets(self.k12.kernel, s12[i1 + k])
                    if vc and vc == vcall_offsets(self.k13.kernel, s13[j1 + k]):
                        continue                                  # 内层虚调用偏移两边相同 = 13 的内层槽没跟着 +1，字节像不等于配得上
                    raw[i1 + k] = (j1 + k, t12[i1 + k][0] == "P")
        if not PORT.SLOT_SHIFT:                                   # 内层对象的类多了一个槽时，转发函数会和它的下一个配上：两侧别的函数位移一致、只有它不同的不算
            inner = {i for i in raw if vcall_offsets(self.k12.kernel, s12[i])}
            plain = [(-1, 0)] + sorted((i, j - i) for i, (j, _) in raw.items() if i not in inner) + [(len(s12), len(s13) - len(s12))]
            for i in inner:
                k = bisect.bisect_left(plain, (i,))
                if plain[k - 1][1] == plain[k][1] != raw[i][0] - i:
                    del raw[i]
        keys = sorted(raw)
        out = {}
        for n, i in enumerate(keys):
            j, strong = raw[i]
            near = [raw[keys[m]][0] - keys[m] for m in (n - 1, n + 1) if 0 <= m < len(keys)]
            out[i] = (j, strong or (j - i) in near)
        return out

    def slot_method(self, name, i):
        """槽 i 在 13 里的内核符号名（沿继承链找第一个有符号的内核类）。"""
        for c in self.chain(name):
            if self.ported(c) or c not in self.vt13k:
                continue
            m = self.slot_map(c)
            if not m or i not in m[0] or i >= m[1]:
                continue
            j = m[0][i][0]
            v = self.vt13(c)
            if v and j < len(v[1]):
                s = self.names13.get(v[1][j])
                if s:
                    return s
        return None

    # ---- 字段重映射
    def layout(self, name):
        """name 的对象按 12 偏移访问时的重映射表；None = 不需要改（全在移植类或大小不变的保留类里）。
        返回 (表, 依据类)。表项 (12 起, 12 止, 位移或 None, 把握)。"""
        for c in self.chain(name):
            if c in PORT.UNBORN:
                break
            if self.ported(c):
                continue
            if PORT.STEPS and c in PORT.STEPS["layout"]:
                return [(lo, hi, d, H) for lo, hi, d in PORT.STEPS["layout"][c]], c
            if c in layouts.load():
                return layouts.load()[c], c
            a, b = self.size12(c), self.size13(c)
            if a and b and a != b:
                up = self.parent(c)
                pa, pb = self.size12(up), self.size13(up)
                if pa and pb and pa != pb and a - pa == b - pb and not self.ported(up):    # 自有字段区长度没变：父类部分照父类的表，自有部分整体平移
                    return [(lo, min(hi, pa), d, q) for lo, hi, d, q in self.layout(up)[0] if lo < pa] + [(pa, a, pb - pa, M), (a, INF, layouts.own_shift(c, a, b), M)], c
                base = next((x for x in self.chain(c)[1:] if self.size12(x) and self.size12(x) == self.size13(x)), None)
                kb = self.size12(base) if base else 0
                return [(0, kb, 0, H), (kb, a, 0, L), (a, INF, layouts.own_shift(c, a, b), M)], c
            return None, c
        return None, None
