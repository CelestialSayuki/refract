"""把 macOS fileset KC 里的一个 kext（或其中一部分类）改写成 iOS 旧式 prelinked KC 能装的 kext。

对象划分（按符号）：函数、数据对象、GOT 槽、stub、字符串节、mod_init/term 表。从种子（整 kext 或给定类）出发
做闭包：引用目标在本 kext 内且已收 → 内部；子集模式下能在 iOS 同名 kext 里解出的 → 外部地址（不复制，
避免重复注册类）；解不出 → 收进来；内核 → 按名字取 iOS 内核地址；其它 kext → 依赖表。

输出布局：__TEXT 与 __DATA_CONST/__DATA 整段照搬（落点与原地址同页内偏移，adrp 只改页号、lo12 不动；
未收对象里的指针清零），代码按函数紧排。代码改写：
- PAC：blraa/braa/retab → blr/br/ret；auth/pac/xpac 系 → nop（HINT 空间的 pacibsp 等在 v8.0 本就是 nop）
- 虚调用：基址来自 vtable（autda 0xcda1 认证 / GOT 取 __ZTV）的 blraa/braa，按（槽偏移, 判别值）换 iOS 槽偏移
- bl/b 到 stub 直接改到最终目标；超出 ±128MB 用 veneer（ldr x16 字面量; br x16）
- LSE 原子指令 → LL/SC 跳板，LDAPR → LDAR（见 lse.py）；其它 v8.0 没有的指令报错
vtable（类与 MetaClass，含无符号的匿名 vtable）去掉填充槽原地压紧。整 kext 用自己的 kmod_info（start/stop
是真入口）；子集模式新造。iOS 内核缺的接口走 shims.py 的桩（接在代码后）。
"""
import bisect
import struct
from collections import defaultdict

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG, ARM64_REG_SP

from patches.lib.epitaxy import isa
from patches.lib.parallel import CORES, fork_map
from patches.system.macos12.kc.kextport import abi, lse, shims

KERNEL = "com.apple.kernel"
VTABLE_PTR_DISC = 0xcda1
NO_DEST = {"cmp", "cmn", "tst", "ccmp", "ccmn", "fcmp", "fcmpe", "fccmp", "fccmpe"}
NOP, RET = 0xd503201f, 0xd65f03c0
COPIED = ("__TEXT", "__DATA_CONST", "__DATA")
PAC_NOP = {"autda", "autdb", "autia", "autib", "autdza", "autdzb", "autiza", "autizb",
           "pacda", "pacdb", "pacia", "pacib", "pacdza", "pacdzb", "paciza", "pacizb", "xpaci", "xpacd"}
SAVED = {f"x{n}" for n in range(19, 31)} | {"fp", "lr"}     # 尾声从栈恢复的寄存器
PAC_BR = {"blraa": "blr", "blrab": "blr", "blraaz": "blr", "blrabz": "blr",
          "braa": "br", "brab": "br", "braaz": "br", "brabz": "br"}
UNSUPPORTED = ("cas", "ldadd", "ldclr", "ldeor", "ldset", "ldsmax", "ldsmin", "ldumax", "ldumin", "swp",
               "stadd", "stclr", "steor", "stset", "stsmax", "stsmin", "stumax", "stumin",
               "ldapr", "ldapur", "stlur", "ldraa", "ldrab", "pacga", "eretaa", "eretab")


M64 = (1 << 64) - 1


class _InOrder(Exception):
    """这个函数要按次序改。"""


def by_size(work, funcs, length, least=0x8000):
    """work([函数…]) 分给几个子进程，每份代码量差不多；返回接起来的结果。"""
    total = sum(map(length, funcs))
    room, parts, size = max(least, total // (3 * CORES)), [[]], 0
    for o in funcs:
        if size >= room:
            parts.append([])
            size = 0
        parts[-1].append(o)
        size += length(o)
    return [x for part in fork_map(work, parts) for x in part]


class PortError(ValueError):
    pass


class Obj:
    __slots__ = ("kind", "start", "end", "name", "sec", "target")

    def __init__(self, kind, start, end, name, sec, target=None):
        self.kind, self.start, self.end, self.name, self.sec, self.target = kind, start, end, name, sec, target

    def __repr__(self):
        return f"<{self.kind} {self.name or hex(self.start)}>"


class Port:
    def __init__(self, fs, ksyms, bundle, keep=None, deps=None):
        """keep(name) → 子集模式的种子判定（None = 整个 kext）；deps：{bundle: IOSMap}（子集模式含本 kext）。"""
        self.fs, self.ksyms, self.b, self.keep, self.deps = fs, ksyms, bundle, keep, {} if deps is None else deps
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.md.detail = True
        from capstone.arm64 import ARM64_REG_X0
        self._X0 = ARM64_REG_X0
        self.disc = None                            # 虚调用换槽表（abi.DiscMap），emit 之前由调用方给
        self.segs = {s["name"]: s for s in fs.kseg[bundle] if s["name"] != "__LINKEDIT"}
        self.names = defaultdict(list)
        for n, (v, b) in fs.syms.items():
            if b == bundle:
                self.names[v].append(n)
        self.fx = fs.fixups
        self.stubs = fs.stubs(bundle)
        self._anon_vtables()
        self._objects()
        self.inc, self.ext, self.errors, self.dead_calls = set(), {}, [], []
        self._written = {}                          # 指令地址 → 它写的寄存器
        self.refs = {}                              # 提前并行算好的函数引用 {函数起点: code_refs}
        self.apart = False                          # 正在子进程里分头改写：不能往代码后面接东西

    # ---- 对象表
    def _objects(self):
        objs = []
        for seg in self.segs.values():
            for x in seg["sections"]:
                a, z, sec = x["addr"], x["addr"] + x["size"], (seg["name"], x["name"])
                if x["name"] in ("__auth_stubs", "__stubs"):
                    step = 16 if x["name"] == "__auth_stubs" else 12
                    objs += [Obj("stub", p, p + step, None, sec, self.stubs[p]) for p in range(a, z, step)]
                elif x["name"] in ("__auth_got", "__got", "__auth_ptr"):
                    objs += [Obj("got", p, p + 8, None, sec) for p in range(a, z, 8)]
                elif x["name"] in ("__cstring", "__os_log"):
                    objs.append(Obj("strings", a, z, x["name"], sec))
                elif x["name"] in ("__mod_init_func", "__mod_term_func"):
                    objs.append(Obj("initlist", a, z, x["name"], sec))
                else:
                    kind = "func" if seg["name"] == "__TEXT_EXEC" else "data"
                    starts = sorted({v for v in self.names if a <= v < z} | {a})
                    for i, s in enumerate(starts):
                        e = starts[i + 1] if i + 1 < len(starts) else z
                        nm = min(self.names[s], key=len) if self.names.get(s) else None
                        objs.append(Obj(kind, s, e, nm, sec))
        text = self.segs["__TEXT"]
        first = self._text_first()
        objs.append(Obj("header", text["vm"], first, "__mh_header", ("__TEXT", "")))   # os_log 的 dso 句柄
        objs.sort(key=lambda o: o.start)
        self.objs = objs
        self.starts = [o.start for o in objs]

    def _text_first(self):
        text = self.segs["__TEXT"]
        return min((x["addr"] for x in text["sections"]), default=text["vm"] + text["vs"])

    def _anon_vtables(self):
        """没有符号的 vtable：前 16 字节为 0、随后是一串认证指针且含填充槽（_RESERVED）的位置，补一个
        __ZTV 名字，让它单独成对象、按 vtable 压紧。"""
        fx = self.fx
        for seg in self.segs.values():
            if not seg["name"].startswith("__DATA"):
                continue
            for x in seg["sections"]:
                a, z = x["addr"], x["addr"] + x["size"]
                ap = a + 16
                while ap < z:
                    f = fx.get(ap)
                    if f is None or not f.auth or ap - 16 in fx or ap - 8 in fx \
                            or any(self.fs.read(ap - 16, 16)) or self.names.get(ap - 16):
                        ap += 8
                        continue
                    end, has_reserved = ap, False
                    while end < z and end in fx and fx[end].auth:
                        has_reserved |= abi.reserved(self.fs, fx[end])
                        end += 8
                    if has_reserved and not any(n.startswith("__ZTV") for n in self.names.get(ap - 16, ())):
                        self.names[ap - 16].append(f"__ZTV.anon.{ap - 16:x}")
                    ap = end + 8

    def obj_at(self, va):
        i = bisect.bisect_right(self.starts, va) - 1
        if i >= 0 and self.objs[i].start <= va < self.objs[i].end:
            return self.objs[i]
        return None

    # ---- 引用
    def _insns(self, o):
        raw = self.fs.read(o.start, o.end - o.start)
        ins = list(self.md.disasm(raw, o.start))
        if not ins or ins[-1].address + 4 >= o.end:
            return ins
        return self._insns_islands(o, raw)

    TERMINATORS = ("b", "br", "ret", "retab", "retaa", "braa", "brab", "braaz", "brabz", "brk")

    def _insns_islands(self, o, raw):
        """函数里嵌了数据（手写汇编的跳转表）：线性反汇编在第一个解不出的字就停，后面的代码（常有被剥名的
        本地函数）会漏改。逐字解码；解不出的字按间隔 ≤64 字节成簇，簇往前延到最近的无条件跳转/返回之后，
        整段当数据岛不改写。"""
        n = len(raw) // 4
        dec = []
        for i in range(n):
            d = list(self.md.disasm(raw[4 * i:4 * i + 4], o.start + 4 * i))
            dec.append(d[0] if d else None)
        bad = [i for i, x in enumerate(dec) if x is None]
        island = set()
        j = 0
        while j < len(bad):
            k = j
            while k + 1 < len(bad) and bad[k + 1] - bad[k] <= 16:
                k += 1
            lo = bad[j]
            while lo > 0 and dec[lo - 1] is not None and dec[lo - 1].mnemonic not in self.TERMINATORS:
                lo -= 1
            island.update(range(lo, bad[k] + 1))
            j = k + 1
        return [x for i, x in enumerate(dec) if i not in island and x is not None]

    def code_refs(self, o):
        """函数对象引用的地址（函数外）。adrp 配对：同一基本块内的 add/ldr/str lo12；配不上的页整页保守收。"""
        out, labels = [], set()
        ins = self._insns(o)
        for x in ins:
            if x.mnemonic in ("b", "bl", "cbz", "cbnz", "tbz", "tbnz") or x.mnemonic.startswith("b."):
                t = x.operands[-1].imm & M64
                labels.add(t)
                if not o.start <= t < o.end:
                    out.append(t)
            elif x.mnemonic == "adr" or (x.mnemonic.startswith("ldr") and len(x.operands) == 2
                                         and x.operands[1].type == ARM64_OP_IMM):
                t = x.operands[-1].imm & M64
                if not o.start <= t < o.end:
                    out.append(t)
        pages = {}
        for x in ins:
            if x.address in labels:
                pages = {}
            if x.mnemonic == "adrp":
                pages[x.operands[0].reg] = (x.operands[1].imm & M64, False)
                continue
            lo = self._lo12(x)
            if lo is not None:
                base, imm = lo
                if base in pages:
                    page, _ = pages[base]
                    out.append(page + imm)
                    pages[base] = (page, True)
            for r in self._writes(x):
                if r in pages:
                    if not pages[r][1]:
                        out.append(("page", pages[r][0]))
                    del pages[r]
        for r, (page, used) in pages.items():
            if not used:
                out.append(("page", page))
        return out

    def _lo12(self, x):
        """add xd, xn, #imm / ldr|str* [xn, #imm] → (xn, 字节偏移)。"""
        if x.mnemonic == "add" and len(x.operands) == 3 and x.operands[2].type == ARM64_OP_IMM \
                and x.operands[1].type == ARM64_OP_REG:
            return x.operands[1].reg, x.operands[2].imm
        if (x.mnemonic.startswith("ldr") or x.mnemonic.startswith("str")) and len(x.operands) == 2 \
                and x.operands[1].type == ARM64_OP_MEM and not x.writeback and x.operands[1].mem.index == 0:
            return x.operands[1].mem.base, x.operands[1].mem.disp
        return None

    def _unspill(self, ins, j):
        """ins[j] 若是 ldr xt, [sp, #d]（修饰值溢出到栈），返回存进 [sp, #d] 的寄存器的定义。"""
        if j is None or ins[j].mnemonic != "ldr" or len(ins[j].operands) != 2:
            return j
        m = ins[j].operands[1]
        if m.type != ARM64_OP_MEM or m.mem.base != ARM64_REG_SP or ins[j].writeback:
            return j
        for q in range(j - 1, -1, -1):
            x = ins[q]
            if x.mnemonic not in ("str", "stp") or x.writeback:
                continue
            mem = x.operands[-1]
            if mem.type != ARM64_OP_MEM or mem.mem.base != ARM64_REG_SP:
                continue
            regs = [op.reg for op in x.operands[:-1]]
            for n, r in enumerate(regs):
                if mem.mem.disp + 8 * n == m.mem.disp:
                    return self._def(ins, q, r, limit=q + 2, skip_restore=True)
        return j

    def _slot_ldr(self, x):
        """取虚函数槽的 ldr：[xn, #imm] 或前变址 [xn, #imm]! → (xn, 偏移, 是否前变址)。"""
        lo = self._lo12(x)
        if lo is not None:
            return lo + (False,)
        if len(x.operands) == 2 and x.operands[1].type == ARM64_OP_MEM and x.writeback \
                and x.operands[1].mem.index == 0 and struct.unpack("<I", x.bytes)[0] & 0xffe00c00 == 0xf8400c00:
            return x.operands[1].mem.base, x.operands[1].mem.disp, True
        return None

    def _writes(self, x):
        if x.mnemonic in NO_DEST:                   # capstone 把比较别名的第一个源当目的寄存器
            return []
        w = self._written.get(x.address)            # 同一条指令在多条路径里反复问
        if w is None:
            try:
                _, w = x.regs_access()
            except Exception:
                w = []
            self._written[x.address] = w
        return w

    def is_vtable(self, o):
        return o.kind == "data" and any(n.startswith("__ZTV") for n in self.names.get(o.start, ()))

    def _vtable_end(self, o):
        """vtable 槽到哪为止（不是 vtable 就是对象开头）。被剥名的静态表（如 IOBluetoothHCIRequest 的
        字符串表）没有符号，会并进前面 vtable 的对象尾巴：那里的指针要照搬，不能跟填充槽一起清零。"""
        if not self.is_vtable(o):
            return o.start
        return o.start + 16 + 8 * len(abi.mac_vtable(self.fs, o.start + 16))

    def data_refs(self, o):
        vt = self.is_vtable(o)
        return [self.fx[a].target for a in range(o.start - o.start % 8, o.end, 8)
                if a in self.fx and a >= o.start and not (vt and abi.reserved(self.fs, self.fx[a]))]

    # ---- 分类与闭包
    def classify(self, t):
        """→ ("int", obj) | ("ext", 地址) | ("inc", obj)（需要收）| ("err", 说明)。"""
        b, _ = self.fs.owner(t)
        if b == self.b:
            o = self.obj_at(t)
            if o is None:
                return "err", f"{t:#x} 不在任何对象里"
            if o.kind == "stub":
                return self.classify(o.target)
            if o in self.inc:
                return "int", o
            if self.keep is not None and o.kind in ("func", "data") and o.name and not self.keep(o.name):
                m = self.deps.get(self.b)
                for n in self.names.get(o.start, []):
                    v = m.resolve(n) if m else None
                    if v:
                        return "ext", v + (t - o.start)
            return "inc", o
        name, base = self._kname(t)
        if b == KERNEL:
            if name and name in self.ksyms:
                return "ext", self.ksyms[name] + (t - base)
            if name in shims.SHIMS and t == base:
                return "ext", self._shim(name)
            return "err", f"iOS 内核没有 {name or hex(t)}"
        m = self.deps.get(b)
        v = m.resolve(name) if m and name else None
        if v:
            return "ext", v + (t - base)
        if name in shims.SHIMS and t == base:
            return "ext", self._shim(name)
        return "err", f"{b}: 解不出 {name or hex(t)}"

    def _kname(self, t):
        n = self.fs.sym_at(t)
        if n:
            return n, t
        # 最近的前一个符号（+偏移），如 vtable 地址点
        a = self.fs.sorted_addr[bisect.bisect_right(self.fs.sorted_addr, t) - 1]
        return self.fs.by_addr[a], a

    def plan(self, seeds=None):
        """闭包。seeds：额外种子对象（如初始化函数）。"""
        todo = []

        def add(o):
            if o not in self.inc:
                self.inc.add(o)
                todo.append(o)
        for o in self.objs:
            if o.kind in ("strings", "header") or (o.sec[1] in ("__kalloc_type", "__kalloc_var")):
                add(o)
            elif self.keep is None and o.kind in ("func", "data"):
                add(o)
            elif self.keep is not None and o.kind in ("func", "data") and o.name and self.keep(o.name):
                add(o)
        for o in seeds or ():
            add(o)
        while todo:
            o = todo.pop()
            if o.kind == "func":
                refs = self.refs.pop(o.start) if o.start in self.refs else self.code_refs(o)
            elif o.kind in ("data", "got"):
                refs = self.data_refs(o)
            else:
                refs = []
            for t in refs:
                if isinstance(t, tuple):                    # 整页保守
                    page = t[1]
                    for p in self.objs[bisect.bisect_left(self.starts, page - 0x4000):]:
                        if p.start >= page + 0x1000:
                            break
                        if p.end > page and p.kind in ("data",):
                            kind, v = self.classify(p.start)
                            if kind == "inc":
                                add(v)
                    continue
                kind, v = self.classify(t)
                if kind == "inc":
                    add(v)
                elif kind == "err":
                    self.errors.append((o.name or hex(o.start), v))
                elif kind == "ext":
                    self.ext[t] = v
                if self.obj_at(t) is not None and self.obj_at(t).kind == "got":
                    add(self.obj_at(t))
        return self

    def init_funcs(self, classes):
        """mod_init 里构造给定类 metaclass 的函数（子集模式的初始化种子），连同同名文件的 mod_term 析构函数。
        构造的类 = 调 OSMetaClass::OSMetaClass 时 x0 指向的 gMetaClass。"""
        ctor = self.fs.syms["__ZN11OSMetaClassC2EPKcPKS_j"][0]
        want = {f"__ZN{len(c)}{c}10gMetaClassE" for c in classes}
        out, files = [], set()
        for o in self.objs:
            if o.kind != "initlist" or o.name != "__mod_init_func":
                continue
            for a in range(o.start, o.end, 8):
                f = self.obj_at(self.fx[a].target)
                built, x0 = set(), None
                for x in self._insns(f):
                    if x.mnemonic == "adrp" and x.operands[0].reg == self._X0:
                        x0 = x.operands[1].imm & M64
                    elif x.mnemonic == "add" and x.operands[0].reg == self._X0 and x0 is not None \
                            and x.operands[2].type == ARM64_OP_IMM:
                        x0 += x.operands[2].imm
                    elif x.mnemonic == "bl":
                        t = x.operands[0].imm & M64
                        o2 = self.obj_at(t)
                        if o2 is not None and o2.kind == "stub":
                            t = o2.target
                        if t == ctor and x0 is not None:
                            built.update(n for n in self.names.get(x0, []) if n.endswith("10gMetaClassE"))
                        x0 = None
                mine = built & want
                if mine and mine != built:
                    raise PortError(f"{f.name} 同时构造新旧类的 metaclass: {sorted(built - mine)}")
                if mine:
                    out.append(f)
                    files.add(f.name.replace("__GLOBAL__sub_I_", ""))
        for o in self.objs:                         # 对应的 mod_term 析构
            if o.kind == "initlist" and o.name == "__mod_term_func":
                for a in range(o.start, o.end, 8):
                    f = self.obj_at(self.fx[a].target)
                    if f.name and f.name.replace("__GLOBAL__sub_D_", "") in files:
                        out.append(f)
        return out

    # ================= 输出 =================
    def emit(self, hdr_va, hdr_room, code_va, dconst_va, data_va):
        """按给定落点生成各块字节。hdr_room：头预留字节（__TEXT 照搬节放在其后、同页内偏移）。
        返回 dict(blobs=[(va, bytes)], slots=[va], sections={段: [(节名, 地址, 大小, flags, align)]},
                  segs={段: (vm, size)}, kmod=va, start=va)。"""
        if self.errors:
            raise PortError(f"闭包有 {len(self.errors)} 个未解引用：{self.errors[:5]}")
        text = self.segs["__TEXT"]
        dc = self.segs.get("__DATA_CONST") or dict(name="__DATA_CONST", vm=0, vs=0, sections=[])
        da = self.segs.get("__DATA") or dict(name="__DATA", vm=0, vs=0, sections=[])
        first = self._text_first()

        def page_delta(old, want):
            return (want - old + 0xfff) & ~0xfff
        self.delta = {"__TEXT": page_delta(first, hdr_va + hdr_room),
                      "__DATA_CONST": page_delta(dc["vm"], dconst_va),
                      "__DATA": page_delta(da["vm"], data_va)}
        self.hdr_va = hdr_va
        funcs = sorted((o for o in self.inc if o.kind == "func"), key=lambda o: o.start)
        self.fmap, cur = {}, code_va
        for o in funcs:
            self.fmap[o.start] = cur
            cur += o.end - o.start
        self.code_end = cur
        self.extra = bytearray()                    # veneer、桩函数、kmod start/stop 桩，接在代码后
        self.extra_slots = []
        self.shim_at = {}
        self.slots = []
        code = bytearray()
        for o, raw in zip(funcs, self._rewrite_all(funcs)):
            code += raw or self._rewrite(o)
        blobs = []
        segs_out, sections = {}, {}
        for seg in (text, dc, da):
            if not seg["vs"]:
                continue
            d = self.delta[seg["name"]]
            lo = first if seg is text else seg["vm"]
            buf = bytearray(self.fs.read(lo, seg["vm"] + seg["vs"] - lo))
            secs = self._data(seg, lo, buf, d)
            blobs.append((lo + d, bytes(buf)))
            sections[seg["name"]] = secs
            segs_out[seg["name"]] = (lo + d, len(buf))
        own = self._own_kmod()
        if own is not None:                         # 整 kext：自己的 kmod_info，start/stop 已随数据重定位
            kmod, start = self.new_addr(self.obj_at(own), own), None
        else:                                       # 子集：新造，接在 __DATA 末尾
            start = self.code_end + len(self.extra)
            self.extra += struct.pack("<II", 0x52800000, RET)        # mov w0, #0; ret
            if "__DATA" not in segs_out:
                segs_out["__DATA"] = (data_va, 0)
            dvm, dsz = segs_out["__DATA"]
            kmod = (dvm + dsz + 7) & ~7
            blobs.append((kmod, bytes(0xc4)))
            segs_out["__DATA"] = (dvm, kmod + 0xc4 - dvm)
            self.slots += [kmod + 0xb4, kmod + 0xbc]
        code += self.extra
        blobs.insert(0, (code_va, bytes(code)))
        self.slots += self.extra_slots
        sections["__TEXT_EXEC"] = [("__text", code_va, len(code), 0x80000400, 2)]
        segs_out["__TEXT_EXEC"] = (code_va, len(code))
        return dict(blobs=blobs, slots=sorted(set(self.slots)), sections=sections, segs=segs_out,
                    kmod=kmod, start=start, own_kmod=own is not None)

    def _own_kmod(self):
        """整 kext 的 kmod_info 地址（plist 的 _PrelinkKmodInfo；_kmod_info 是本地符号，fileset 里已剥掉）。"""
        if self.keep is not None:
            return None
        v = self.fs.kinfo[self.b].get("_PrelinkKmodInfo")
        if v is None:
            raise PortError(f"{self.b} 没有 _PrelinkKmodInfo")
        v &= M64
        o = self.obj_at(v)
        if o is None or o not in self.inc or v + 0xc4 > o.end:
            raise PortError(f"{self.b} kmod_info {v:#x} 不在收录的数据对象里")
        if v + 0xb4 not in self.fx:
            raise PortError(f"{self.b} kmod_info 没有 start 指针")
        return v

    def new_addr(self, o, t):
        if o.kind == "func":
            return self.fmap[o.start] + (t - o.start)
        if o.kind == "header":
            return self.hdr_va + (t - o.start)
        return t + self.delta[o.sec[0]]

    def final(self, t):
        kind, v = self.classify(t)
        if kind == "int":
            return self.new_addr(v, t)
        if kind == "ext":
            return v
        raise PortError(f"{t:#x} 没有归宿（{kind} {v}）")

    # ---- 代码
    def _shim(self, name):
        """桩函数地址：规划阶段返回占位 1；emit 时第一次用到才接在代码后。"""
        if not hasattr(self, "extra"):
            return 1
        if name not in self.shim_at:
            at = self._tail()
            self.extra += shims.assemble(name, at, self.ksyms)
            self.shim_at[name] = at
        return self.shim_at[name]

    def _tail(self):
        """往代码后面接东西的位置。"""
        if self.apart:
            raise _InOrder
        return self.code_end + len(self.extra)

    def _rewrite_all(self, funcs):
        """各函数改好的代码：分给几个子进程。要往代码后面接东西的（位置和先后有关）给 None，由调用者按次序就地改。"""
        def some(part):
            self.apart, out = True, []
            for o in part:
                self.errors = []
                try:
                    raw = bytes(self._rewrite(o))
                except _InOrder:
                    raw = None
                out.append((raw, self.errors))
            self.apart = False
            return out
        out = []
        for raw, errors in by_size(some, funcs, lambda o: o.end - o.start):
            out.append(raw)
            if raw is not None:
                self.errors += errors
        return out

    def _veneer(self, target):
        at = self._tail()
        self.extra += struct.pack("<IIQ", 0x58000050, 0xd61f0200, target)   # ldr x16, #8; br x16; .quad
        self.extra_slots.append(at + 8)
        return at

    def _rewrite(self, o):
        raw = bytearray(self.fs.read(o.start, o.end - o.start))
        ins = self._insns(o)
        idx = {x.address: i for i, x in enumerate(ins)}
        base_new = self.fmap[o.start]
        put = lambda pc, w: struct.pack_into("<I", raw, pc - o.start, w)
        word = lambda pc: struct.unpack_from("<I", raw, pc - o.start)[0]
        edits = {}
        # 虚调用偏移
        jumps = self._jumps(ins)
        for i, x in enumerate(ins):
            # autia：OSMemberFunctionCast 把虚函数取出来存着（如 UART 传输的接收回调），不当场调用
            if x.mnemonic in (*PAC_BR, "autia") and len(x.operands) == 2:
                paths = self._joins(i, ins, jumps)
                for path in paths:
                    self._vcall(path, len(path) - 1, edits, shared=len(paths) > 1)
        self._check_slots(o, ins, edits)
        dead = {d[0] for d in self.dead_calls}
        for pc, w in edits.items():
            put(pc, w)
        # 指向代码页的 adrp：先配对
        code_pairs = self._code_adrp_pairs(o, ins)
        for x in ins:
            pc, m = x.address, x.mnemonic
            npc = base_new + (pc - o.start)
            w = word(pc)
            if m in PAC_NOP:
                put(pc, NOP)
            elif m in PAC_BR and pc in dead:
                put(pc, 0xd4200000 | (0xdead << 5))                  # brk #0xdead
            elif m in PAC_BR:
                rn = (w >> 5) & 31
                put(pc, (0xd63f0000 if PAC_BR[m] == "blr" else 0xd61f0000) | (rn << 5))
            elif m in ("retaa", "retab"):
                put(pc, RET)
            elif m.startswith(UNSUPPORTED):
                if lse.inplace(w) is not None:
                    put(pc, lse.inplace(w))
                elif lse.classify(w) in ("amo", "cas", "casp"):
                    at = self._tail()
                    tramp = lse.trampoline(w, at, npc + 4)
                    self.extra += struct.pack(f"<{len(tramp)}I", *tramp)
                    put(pc, isa.b(npc, at))
                else:
                    self.errors.append((o.name, f"{pc:#x} {m} {x.op_str}"))
            elif m in ("b", "bl"):
                t = x.operands[0].imm & M64
                if o.start <= t < o.end:
                    continue
                dest = self.final(t)
                put(pc, isa.encode_pc(w, npc, dest if abs(dest - npc) < 1 << 27 else self._veneer(dest), 26, 0))
            elif m in ("cbz", "cbnz", "tbz", "tbnz") or m.startswith("b."):
                t = x.operands[-1].imm & M64
                if o.start <= t < o.end:
                    continue
                put(pc, isa.encode_pc(w, npc, self.final(t), 14 if m in ("tbz", "tbnz") else 19, 5))
            elif m == "adr" or (m.startswith("ldr") and len(x.operands) == 2 and x.operands[1].type == ARM64_OP_IMM):
                t = x.operands[-1].imm & M64
                if o.start <= t < o.end:
                    continue
                put(pc, isa.set_adr(w, npc, self.final(t)) if m == "adr" else isa.encode_pc(w, npc, self.final(t), 19, 5))
            elif m == "adrp":
                page = x.operands[1].imm & M64
                if pc in code_pairs:
                    newpage, lows = code_pairs[pc]
                    for upc, lo12 in lows:
                        uw = word(upc)
                        put(upc, (uw & 0xffc003ff) | (lo12 << 10))
                else:
                    seg = self._page_seg(page)
                    if seg is None:
                        raise PortError(f"{o.name} {pc:#x} adrp 页 {page:#x} 不在本 kext 段里")
                    newpage = page + self.delta[seg]
                put(pc, isa.set_adr(w, npc, newpage))
        return raw

    def _page_seg(self, page):
        for name in COPIED:
            s = self.segs[name]
            if s["vm"] < page + 0x1000 and page < s["vm"] + s["vs"]:
                return name
        return None

    @staticmethod
    def _imm12_scale(x):
        """lo12 用法的立即数缩放位数：add 不缩放；ldr/str（无符号偏移）按访问宽度。"""
        if x.mnemonic == "add":
            return 0
        w = struct.unpack("<I", x.bytes)[0]
        size, vec, opc = w >> 30, (w >> 26) & 1, (w >> 22) & 3
        return 4 if vec and size == 0 and opc & 2 else size

    def _code_adrp_pairs(self, o, ins):
        """要改 lo12 的 adrp：
        - 页在 __TEXT_EXEC（取函数地址）：函数紧排后地址都变，同块内的 add 逐个换成新目标；
        - 页在照搬的数据段、但用到的对象在宿主同名 kext 里（子集模式解成外部地址，本地副本是清零的）：
          整组换到宿主地址。其余数据页 adrp 只改页号（_rewrite 默认路径）。
        同一 adrp 喂的所有用法新目标须在同一页。返回 {adrp pc: (新页, [(use pc, 新 imm12 字段)])}。"""
        tx = self.segs["__TEXT_EXEC"]
        out, uses, opaque, labels, pages = {}, defaultdict(list), set(), set(), {}
        for x in ins:
            if x.mnemonic in ("b", "bl", "cbz", "cbnz", "tbz", "tbnz") or x.mnemonic.startswith("b."):
                labels.add(x.operands[-1].imm & M64)
        for x in ins:
            if x.address in labels:
                pages = {}
            if x.mnemonic == "adrp":
                page = x.operands[1].imm & M64
                pages[x.operands[0].reg] = (x.address, page)
                uses[x.address]
                continue
            lo = self._lo12(x)
            if lo is not None and lo[0] in pages:
                apc, page = pages[lo[0]]
                uses[apc].append((x, page + lo[1]))
            else:
                for r in x.regs_access()[0]:
                    if r in pages:
                        opaque.add(pages[r][0])         # 读页基址但不是 add/ldr/str lo12（如 ldp）
            for r in self._writes(x):
                pages.pop(r, None)
        for apc, us in uses.items():
            page = next(x.operands[1].imm & M64 for x in ins if x.address == apc)
            code = tx["vm"] <= page + 0xfff and page < tx["vm"] + tx["vs"]
            if code and any(x.mnemonic != "add" for x, _ in us):
                raise PortError(f"{o.name} {apc:#x} 指向代码页的 adrp 用法不是 add")
            seg = None if code else self._page_seg(page)
            new = []
            for x, t in us:
                if code:
                    nt = self.final(t)
                else:
                    kind, v = self.classify(t)
                    nt = v if kind == "ext" else None
                new.append((x, t, nt))
            if not code and all(nt is None for _, _, nt in new):
                continue
            if (code and not us) or (not code and apc in opaque):
                raise PortError(f"{o.name} {apc:#x} adrp 有配不上 lo12 的用法，没法整组改址")
            fixed = [(x, t, nt if nt is not None else t + self.delta[seg]) for x, t, nt in new]
            npage = {nt & ~0xfff for _, _, nt in fixed}
            if len(npage) != 1:
                raise PortError(f"{o.name} {apc:#x} 一个 adrp 喂的地址重定位后不在同一页")
            lows = []
            for x, t, nt in fixed:
                sc = self._imm12_scale(x)
                if (nt & 0xfff) % (1 << sc):
                    raise PortError(f"{o.name} {x.address:#x} 新 lo12 {nt & 0xfff:#x} 不满足 {1 << sc} 对齐")
                lows.append((x.address, (nt & 0xfff) >> sc))
            out[apc] = (npage.pop(), lows)
        return out

    def _def(self, ins, i, reg, limit=64, skip_restore=False):
        """ins[i] 之前最近一次写 reg 的指令下标（线性往回找）。skip_restore：跳过从栈恢复的写
        （别的出口块里的尾声 ldp，线性顺序上会挡在真正的定义前面）。"""
        for j in range(i - 1, max(-1, i - limit), -1):
            if reg in self._writes(ins[j]):
                x = ins[j]
                if skip_restore and x.mnemonic == "ldp" and x.reg_name(reg) in SAVED and any(
                        op.type == ARM64_OP_MEM and op.mem.base == ARM64_REG_SP for op in x.operands):
                    continue
                return j
        return None

    @staticmethod
    def _jumps(ins):
        """目标地址 → 跳到它的指令下标（函数内）。"""
        out = defaultdict(list)
        for p, x in enumerate(ins):
            if x.mnemonic in ("b", "cbz", "cbnz", "tbz", "tbnz") or x.mnemonic.startswith("b."):
                out[x.operands[-1].imm & M64].append(p)
        return out

    def _joins(self, i, ins, jumps):
        """几条路径共用一条 blraa（尾部合并，如 IOBluetoothFamily 0xaa504）：槽的 ldr 在跳过来的那一块里，
        线性往回找只能看到其中一条。返回到 blraa 为止的全部路径（指令序列），第一条是线性的。"""
        paths, seen = [ins[:i + 1]], set()
        for path in paths:                          # 边遍历边追加：广度优先
            end, call = len(path) - 1, path[-1]
            defs = [self._def(path, end, call.operands[1].reg), self._def(path, end, call.operands[0].reg)]
            floor = max(0, end - 64)
            first = floor if None in defs else min(defs)
            # vtable 基址可能也在跳过来的那一块里：往前延到上一条无条件跳转为止（校验失败的 brk 不算）
            while first > floor and (path[first - 1].mnemonic == "brk"
                                     or path[first - 1].mnemonic not in self.TERMINATORS):
                first -= 1
            for q in range(first, end + 1):
                for p in jumps.get(path[q].address, ()):
                    key = (p, end - q, path[q].address)     # 循环里同一地址会出现两次，按离 blraa 的距离区分
                    if key not in seen:
                        seen.add(key)
                        paths.append(ins[:p] + path[q:])
        return paths

    def _check_slots(self, o, ins, edits):
        """核对没漏改：编译器固定写法 add xM, xV, #off / ldr xT, [xV, #off] / movk xM, #disc, lsl #48。"""
        for i, x in enumerate(ins):
            if x.mnemonic != "movk" or x.operands[1].shift.value != 48:
                continue
            a = self._def(ins, i, x.operands[0].reg, limit=8)
            if a is None or ins[a].mnemonic != "add" or ins[a].operands[2].type != ARM64_OP_IMM:
                continue
            base, off = ins[a].operands[1].reg, ins[a].operands[2].imm
            for y in ins[max(0, a - 4):i + 5]:
                slot = self._slot_ldr(y) if y.mnemonic == "ldr" else None
                if slot != (base, off, False) or y.address in edits:
                    continue
                k = self._def(ins, a, base)
                if k is None or self._vtable_base(ins, k) != 0:
                    continue
                try:
                    new = self.disc(off, x.operands[1].imm)
                except KeyError:
                    continue
                if new != off:
                    self.errors.append((o.name, f"{y.address:#x} 虚调用槽 {off:#x} 没改成 {new:#x}"))

    def _vcall(self, ins, i, edits, shared=False):
        """blraa/braa Xt, X17：判别值来自 movk x17；Xt = ldr [Xa, #imm]；Xa = vtable 基址(+偏移)。"""
        def put(at, word):
            if edits.setdefault(at, word) != word:
                raise PortError(f"{at:#x} 两条路径要求不同的改写")
        x = ins[i]
        rt, rk = x.operands[0].reg, x.operands[1].reg
        j = self._def(ins, i, rk)
        if j is None or ins[j].mnemonic != "movk" or ins[j].operands[1].shift.value != 48:
            return
        disc = ins[j].operands[1].imm
        j = self._def(ins, i, rt, limit=64)         # 尾调用：槽在尾声之前就取好了
        if j is None or ins[j].mnemonic != "ldr" or self._slot_ldr(ins[j]) is None:
            return
        ldr, (ra, off1, pre) = ins[j], self._slot_ldr(ins[j])
        k = self._def(ins, j, ra)
        contrib, off2, base_reg, kb = None, 0, ra, k
        kd = None
        if k is not None and ins[k].mnemonic == "add" and len(ins[k].operands) == 3 \
                and ins[k].operands[1].type == ARM64_OP_REG:
            kd = self._def(ins, k, ins[k].operands[1].reg)
        # adrp+add 是 __ZTV 地址本身（父类调用），不是槽偏移
        if k is not None and ins[k].mnemonic == "add" and len(ins[k].operands) == 3 \
                and not (kd is not None and ins[kd].mnemonic == "adrp"):
            a = ins[k]
            if a.operands[2].type == ARM64_OP_IMM:
                contrib, off2, base_reg = ("add", a), a.operands[2].imm, a.operands[1].reg
            elif a.operands[2].type == ARM64_OP_REG:
                m_ = self._def(ins, k, a.operands[2].reg)
                if m_ is not None and ins[m_].mnemonic == "mov" and ins[m_].operands[1].type == ARM64_OP_IMM:
                    contrib, off2, base_reg = ("mov", ins[m_]), ins[m_].operands[1].imm, a.operands[1].reg
                else:
                    return
            kb = self._def(ins, k, base_reg)
        unsure = []
        adj = None if kb is None else self._vtable_base(ins, kb, unsure)
        if adj is None:
            return
        off = off1 + off2 + adj                 # 相对地址点的槽偏移
        try:
            new = self.disc(off, disc)
        except KeyError:
            if unsure or x.mnemonic == "autia":  # 修饰值没追到、槽也对不上：不是 C++ vtable，原样留着
                self.unsure = getattr(self, "unsure", []) + [(x.address, off, disc)]
                return
            # macOS KC 里没有任何类在这个槽用这个判别值：调用对象的类不在 ARM 上（如 x86 的 ACPI 设备，
            # 前面 metaCast 必然失败），这条路径走不到。换成 brk，真走到就明确 panic。
            # 别的路径还要用这条 blraa 时只断这条路径（换 ldr）。
            if shared:
                put(ldr.address, 0xd4200000 | (0xdead << 5))
            else:
                self.dead_calls.append((x.address, off, disc))
            return
        if new == off:
            return
        want = new - adj                        # 指令里要编码的总偏移
        if contrib is None or off2 == 0:
            imm = want
            target = ldr
        elif off1 == 0:
            imm, target = want, None
        else:
            imm, target = want - off2, ldr      # add 是地址点修正等，改 ldr
        if target is ldr:
            w = struct.unpack("<I", ldr.bytes)[0]
            if pre:                                 # ldr xt, [xn, #imm]!：imm9 有符号
                if not -256 <= imm <= 255:
                    raise PortError(f"{x.address:#x} 新槽偏移 {imm:#x} 放不进前变址 ldr")
                put(ldr.address, (w & 0xffe00fff) | ((imm & 0x1ff) << 12))
                return
            if imm < 0 or imm % 8 or imm // 8 > 0xfff:
                raise PortError(f"{x.address:#x} 新槽偏移 {imm:#x} 放不进 ldr")
            put(ldr.address, (w & 0xffc003ff) | ((imm // 8) << 10))
            return
        kind, ci = contrib
        w = struct.unpack("<I", ci.bytes)[0]
        if kind == "add":
            if not 0 <= imm <= 0xfff or ci.operands[2].shift.value:
                raise PortError(f"{ci.address:#x} 新槽偏移 {imm:#x} 放不进 add")
            put(ci.address, (w & 0xffc003ff) | (imm << 10))
        else:
            if w & 0x7f800000 != 0x52800000 or (w >> 21) & 3 or not 0 <= imm <= 0xffff:
                raise PortError(f"{ci.address:#x} 偏移不是 movz #imm16")
            put(ci.address, (w & 0xffe0001f) | (imm << 5))

    def _vtable_base(self, ins, k, sure=None):
        """ins[k] 写的寄存器若是 vtable 基址，返回它相对地址点（__ZTV+16）的字节差，否则 None。
        autda（0xcda1）认证的对象 vtable 指针就是地址点；
        修饰值线性上追不到（循环外算好、中间被别的出口块覆盖）时也返回 0 并记进 sure：
        （槽偏移, 判别值）在 vtable 表里查得到才算数。GOT 取 / adrp+add 得到的是 __ZTV 符号 + 常量。"""
        y = ins[k]
        if y.mnemonic == "autda":                   # 修饰寄存器可能在函数开头就算好（this|0xcda1 提到循环外）
            j = self._def(ins, k, y.operands[1].reg, limit=k + 2, skip_restore=True)
            j = self._unspill(ins, j)
            if j is not None and ins[j].mnemonic in ("movk", "mov", "movz") and ins[j].operands[1].type == ARM64_OP_IMM:
                return 0 if ins[j].operands[1].imm == VTABLE_PTR_DISC else None
            return 0 if sure is None else sure.append(y.address) or 0
        lo = self._lo12(y)
        if lo is None:
            return None
        j = self._def(ins, k, lo[0])
        if j is None or ins[j].mnemonic != "adrp":
            return None
        a = (ins[j].operands[1].imm & M64) + lo[1]
        if y.mnemonic == "ldr":                     # GOT 槽
            f = self.fx.get(a)
            if not f:
                return None
            a = f.target
        _, base = self._kname(a)
        return a - base - 16 if any(n.startswith("__ZTV") for n in self.fs.names_at(base)) else None

    # ---- 数据
    def _data(self, seg, lo, buf, d):
        """搬运段里的指针：收了的对象改成最终地址并登记 KASLR，其余清零；vtable 去填充压紧；
        mod_init/term 只留收了的函数。返回节表。"""
        hi = seg["vm"] + seg["vs"]
        put = lambda va, v: struct.pack_into("<Q", buf, va - lo, v)
        if not hasattr(self, "_fx_sorted"):
            self._fx_sorted = sorted(self.fx)
        i0, i1 = bisect.bisect_left(self._fx_sorted, lo), bisect.bisect_left(self._fx_sorted, hi)
        for a in self._fx_sorted[i0:i1]:            # 含 4 字节对齐的槽（kmod_info 是 pack(4)）
            o = self.obj_at(a)
            if o is not None and o in self.inc and o.kind in ("data", "got") and a >= self._vtable_end(o):
                put(a, self.final(self.fx[a].target))
                self.slots.append(a + d)
            else:
                put(a, 0)
        for o in self.inc:                          # vtable
            if self.is_vtable(o) and o.sec[0] == seg["name"]:
                kept = [f for _, f in abi.unpad(self.fs, abi.mac_vtable(self.fs, o.start + 16))]
                ap = o.start + 16
                for n, f in enumerate(kept):
                    put(ap + 8 * n, self.final(f.target))
                    self.slots.append(ap + 8 * n + d)
        secs = []
        for x in seg["sections"]:
            size = x["size"]
            if x["name"] in ("__mod_init_func", "__mod_term_func"):
                keep = [self.final(self.fx[a].target) for a in range(x["addr"], x["addr"] + x["size"], 8)
                        if self.obj_at(self.fx[a].target) in self.inc]
                buf[x["addr"] - lo:x["addr"] - lo + x["size"]] = bytes(x["size"])
                for n, v in enumerate(keep):
                    put(x["addr"] + 8 * n, v)
                    self.slots.append(x["addr"] + 8 * n + d)
                size = 8 * len(keep)
            secs.append((x["name"], x["addr"] + d, size, x["flags"], x["align"]))
        return secs

    def exports(self):
        """emit 之后：收了的具名对象 → 新地址（供后移植的 kext 解析对本 kext 的引用）。"""
        out = {}
        for o in self.inc:
            if o.kind in ("func", "data"):
                for n in self.names.get(o.start, ()):
                    out[n] = self.new_addr(o, o.start)
        return out
