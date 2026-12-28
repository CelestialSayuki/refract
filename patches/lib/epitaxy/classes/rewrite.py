"""A7 kext 机器码里写死的偏移的改写计划（12.5.8 → 13.7，离线，只出计划，不改字节）。

两类偏移：
1. 虚调用（vcall）：所有"从虚表取槽"的读（`ldr xN,[xV,#slot*8]`，xV = `ldr xV,[obj]`；含 `blr`/`br` 尾调用、ldp 取两槽、
   取槽后不调用只比较的读）。新槽 = 接收者类的 12→13 槽映射（rewrite_classes.Registry.slot_map）：
   - 保留类（内核/共有 kext 的 13 版本）：槽 <12 不变；IOService 家族 12–166 一律 +1（synth.ioservice_map）；
     其余按 12/13 同名类虚表的槽函数对齐，锚点之间位移一致才插值（medium），对不上的进 unknown。
     转发桩（`this->成员->vt[o]`）两边字节相同的配对不当锚点（13 内层槽已 +1），改按 (成员, o+8) 的唯一 13 桩配（medium）。
     接进 family_build 时，凡是 kernel_map 算过的基类，一律换成它实际用来重建虚表的那份映射（set_kept_map），保证一致。
   - 移植类（18 个 A7 kext 与按 A 方案整族搬的 ApplePMGR 的类；接进 family_build 时 = 全部成员的类）：继承槽走父类映射，
     新增槽接在父类 13 虚表之后（与 synth.full_map / rebuild_vtable 同一规则）。
   - kext 自己的非 OSObject 类（虚表槽全指向本 kext 代码）：原样搬，槽不变。
2. 字段（field）：B 方案的基类（保留 13 基类、A7 子类自有字段平移）上，经 this 或经指针对 B 基类对象的
   `ldr/str/ldp/stp/ldur/stur/ldrb/ldrh/...[x,#off]` 与取成员地址的 `add xd,obj,#off`。重映射表由 layouts 从两边函数的访问推出；
   没推出来的保留基类用"基类内部不变（low）、基类大小之后整体平移差量（medium）"。
3. 实例大小：B 家族类的 OSMetaClass 构造（`mov w3,#size`）与 operator new 前的 `mov w0,#size`（new 的结果随后被写入该类虚表）。

接收者类型推断（rewrite_flow.Engine）：kext 内每个函数做前向抽象解释（基本块 + 合流，不做 SSA），入口种子：
- 虚表槽里的函数：x0 = 所属类（多个类共用取最近公共基类），x1.. = 该槽在 13 里的内核符号名解出的参数类型（如 start(IOService*)）；
- kext 内直接 bl/b 的调用点实参（跨函数只传类型，取所有调用点的合流，任何一处推不出即不知道）；
- 回调：timerEventSource/interruptEventSource/commandGate/IOWorkLoop::runAction/thread_call_allocate/addMatchingNotification/
  registerInterest/registerInterrupt 的 owner/target 参数；地址被别处拿走或被别的 kext 调用的函数入口全未知。
函数内的类型来源：`OSMetaClassBase::safeMetaCast(x, 元类对象)`（OSDynamicCast）、静态工厂与 getter（13 符号名查 FACTORY/VGETTER 表，
`Class::withXxx` 一律返回 Class）、构造（往 [x] 写某类虚表 → x 就是该类；内核基类构造/析构返回 this）、字段表
（`str` 进 (所属类, 偏移) 的对象类型，`ldr` 取出，medium）、全局变量表、kext 内函数的返回类型（所有 ret 一致才用）。
栈槽按相对入口 sp 的位移跟踪，栈地址作为实参传出后清空。推不出、或推出的类虚表比槽号短（类型推宽了）的站点进 unknown，不猜。

编码：ldr 无符号偏移按访问宽度缩放（x 8、w 4、h 2、b 1、q 16），ldur/stur/前后变址 9 位有符号，ldp/stp 7 位有符号按元素宽度缩放，
add 12 位（可 lsl 12）。放不下或对不齐的给 failures（不截断）；uimm 对不齐但落在 -256..255 的提示可改 ldur（不自动改）。

已知限制（不放心的地方）：
- 字段表靠 store 推，一个字段只要有一次存入的是推错的类型就会把读出它的所有调用推错（合流取公共基类缓解，但同族兄弟类会被合成基类）。
- 只有"基址类型已知"的访存才进字段改写；基址推不出的 B 家族访问会漏（统计里给"B 家族函数里基址不明的访存数"作风险量）。
- 经 memcpy/bzero 整块拷贝对象区域、按寄存器常量偏移访问（`mov x8,#off; ldr [x0,x8]`）不识别。
- 回调只认列出的几个注册函数；IOCommandGate::runAction 的 owner 不推（入口全未知）。
- 共有 kext 类的 13 虚表来自 classes13 + getMetaClass 认领；IOMobileFramebuffer 等 13 槽数比 12 少很多的类，
  映射全靠对齐锚点，锚点外进 unknown。
- IOAcceleratorFamily2 与 family_build 一致按保留 13 处理：AGXG3 自有字段按"13 基类大小 − 12 基类大小"整体平移（medium），
  基类内部字段经 this 访问的不改（low）。
- 回归（rewrite_check，12/13 共有的 14 个 kext，同函数对里逐个比 13 实际偏移）：已确定站点 218/220 一致，
  unknown 约 57%；两处不一致是两边编译出的调用序列错位，不是映射错。

接 family_build：FamilyBuilder(rewrite_offsets=True) 在 relocate_code 之前对每个成员 apply 计划里 high/medium、编码成功的项；
False = 旧产物逐字节不变。统计写进 audit.json 的 offset_rewrites。

结果是 Plan（list[Rewrite]，另有 .unknown/.failures/.field_unknown/.stats）。
"""
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

import re

import numpy as np

from patches.lib.kernel.image import qwords
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes import data
from patches.lib.epitaxy.classes.calls import branch_sites, externals
from patches.lib.epitaxy.classes.images import K12, K13, per_kernel
from patches.lib.epitaxy.classes.inventory import missing_kexts
from patches.lib.epitaxy.classes.maps import load_auto, known
from patches.lib.epitaxy.classes.rewrite_classes import CONF, H, L, M, Registry
from patches.lib.epitaxy.classes.rewrite_flow import ARGS, BOT, Code, Engine, param_types
from patches.lib.epitaxy.classes.rewrite_isa import chain_words, decode, reencode, to_unscaled, tramp_words
from patches.lib.epitaxy.classes.twin import Twin, written
from patches.lib.kernel.merged_kc import BASE, va_of

PORT = port.current()


@dataclass
class Rewrite:
    address: int                 # 12 里指令地址
    old: int                     # 原指令字
    new: int | None              # 新指令字（None = 编码不了，见 failures）
    kind: str                    # vcall | field
    basis: str                   # 依据：接收者类/基类、槽映射来源
    confidence: str              # high | medium | low
    receiver: str | None = None  # 接收者类（vcall）或对象类（field）
    old_off: int = 0             # 原偏移（字节）
    new_off: int = 0             # 新偏移
    call: int | None = None      # vcall：对应的 blr/br 地址（只读槽不调用时为 None）
    detail: str = ""
    tramp: list | None = None    # 偏移改完放不进原指令：替代指令序列（放进跳板，原处换成 b 跳板；builder 负责）

    @property
    def changed(self):
        return self.old_off != self.new_off


class Plan(list):
    def __init__(self, bundle):
        super().__init__()
        self.bundle = bundle
        self.unknown = []        # [dict(address, kind, reason, …)]
        self.failures = []       # 需要改但编码不了 / 自相矛盾：[Rewrite 或 dict]
        self.field_unknown = []  # B 基类字段：13 已删或未核对的区间
        self.stats = {}


class Context:
    """一次运行里共享的东西：两个内核、类注册表、对应表。"""

    def __init__(self, k12=None, k13=None, kept_extra=(), ported_extra=()):
        self.k12, self.k13 = k12 or K12(), k13 or K13()
        self.reg = Registry(self.k12, self.k13, ported_extra=ported_extra, kept_extra=kept_extra)
        self.missing = missing_kexts(self.k12, self.k13)
        self.const_ranges = self.k12.ranges("__DATA_CONST", "__TEXT")
        self.data_ranges = self.k12.ranges("__DATA", "__BOOTDATA")
        self._inbound = self._registered = None
        self._twins = {}

    def warm(self):
        """改写每个 kext 都要用的，先算好让子进程继承。"""
        self.inbound()
        self._everyone()
        _pointer_targets(self.k12)

    def twin(self, bundle):
        """这个 kext 与新内核里近亲的逐条对照（没有近亲就是空的）。"""
        if bundle not in self._twins:
            self._twins[bundle] = Twin(self, bundle)
        return self._twins[bundle]

    def _everyone(self):
        if self._registered is None:
            self._registered = {b: set(self.reg._metas13(b)) for b in self.k13.kexts if b not in PORT.ORDER}

    def twice(self, bundle, present):
        """这个 kext 的类在新内核里（present 是还留着的 kext）已经有人注册：{kext: [类]}。"""
        self._everyone()
        mine = {n for n, i in self.reg.info12.items() if i["owner"] == bundle and n not in PORT.KEPT_IN}
        return {b: sorted(mine & names) for b, names in self._registered.items() if b in present and mine & names}

    def inbound(self):
        """别的 A7 kext 直接调进来的目标（这些入口有看不见的调用者）。"""
        if self._inbound is None:
            s = set()
            for b in self.missing:
                s.update(t for _, t, _ in externals(self.k12.code(b)))
            self._inbound = s
        return self._inbound


@lru_cache(maxsize=1)
def context():
    """本进程共用的一份。要在函数配对（pairs、match）备齐之后才取。"""
    return Context()


@lru_cache(maxsize=1)
def shared():
    """共用的那一份，类和槽号都先算好；这一步要用版本差异表。"""
    ctx = context()
    ctx.reg.warm()
    return ctx


def _hooks(ctx, bundle, plain):
    reg, k12 = ctx.reg, ctx.k12
    pairs = dict(reg.pairs)
    pairs.update(known())
    names13 = reg.names13

    def ext_name(t):
        t13 = pairs.get(t)
        return names13.get(t13) if t13 else None

    def const_load(a):
        if not any(lo <= a < hi for lo, hi in ctx.const_ranges):
            return None
        try:
            v = struct.unpack("<Q", k12.kernel.read(a, 8))[0]
        except ValueError:
            return None
        return ("c", va_of(v)) if v and (v >> 36) and (v & 0xfffffffff) >= 0x004000000 else ("c", v)

    def vtable_class(slot0):
        return reg.vt_name12.get(slot0 - 16) or plain.get(slot0 - 16)

    def slot_method(cls, off):
        if cls.startswith("plain@") or off % 8:
            return None
        return reg.slot_method(cls, off // 8)

    return dict(ext_name=ext_name, const_load=const_load, vtable_class=vtable_class,
                meta_class=reg.meta12.get, slot_method=slot_method, read=k12.kernel.read,
                data_segment=lambda a: any(lo <= a < hi for lo, hi in ctx.data_ranges))


def _address_taken(code_base, raw):
    """代码里 adrp+add 取到的、落在本段代码里的地址。"""
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    out = set()
    for i in map(int, np.nonzero((w[:-1] & 0x9f000000) == 0x90000000)[0]):
        a, b = int(w[i]), int(w[i + 1])
        if (b & 0xff800000) != 0x91000000 or (b >> 5) & 31 != a & 31:
            continue
        imm = ((a >> 29) & 3) | (((a >> 5) & 0x7ffff) << 2)
        if imm & 0x100000:
            imm -= 0x200000
        t = ((code_base + i * 4) & ~0xfff) + (imm << 12) + ((b >> 10) & 0xfff)
        if code_base <= t < code_base + len(raw) and t % 4 == 0:
            out.add(t)
    return out


# 13 的保留基类里已删除的字段（12 偏移）：本 kext 往里写的 store 改 nop，否则写坏 13 挪到这个位置的别的字段。
# IOMobileFramebuffer+0xcc8：ADBE0 按 appleTV-VID0/1 属性记的标志；13 的 0xcc8 是链表头指针，写 0 会清掉它的低 32 位。
DELETED_FIELDS = {("IOMobileFramebuffer", 0xcc8)}


_touched = {}                                               # 指令字 → 读写到的 0～17 号寄存器（位图，整数和向量寄存器都算）


def _touch(words):
    """这些指令字用 capstone 按操作数判一遍，记进 _touched。只和字有关、和地址无关，一个字只反汇编一次。"""
    import capstone
    from capstone import arm64 as A
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    md.detail = True
    md.skipdata = True
    _touched.update(dict.fromkeys(words, 0))
    for ins in md.disasm(struct.pack(f"<{len(words)}I", *words), 0):
        if ins.id == 0:
            continue
        for op in ins.operands:
            regs = (op.reg,) if op.type == A.ARM64_OP_REG else (op.mem.base, op.mem.index) if op.type == A.ARM64_OP_MEM else ()
            for name in (ins.reg_name(r) for r in regs if r):
                if name[0] in "xwbhsdqv" and name[1:].isdigit():
                    _touched[words[ins.address // 4]] |= 1 << int(name[1:])


def pick_scratch(code, pc, window=0x400):
    """pc 前后 window 字节里一次都没读写过的 x16/x17（w/x 同算）；都用过返回 None。
    x16/x17 是调用者保存的临时寄存器，不会跨函数存活，窗口内没出现 = 跳板里借一下不会破坏活值。"""
    words = {code.word(a) for a in range(pc - window, pc + window, 4) if code.contains(a)}
    if fresh := [w for w in words if w not in _touched]:
        _touch(fresh)
    used = 0
    for w in words:
        used |= _touched[w]
    # 先 IP0/IP1，其次 x9–x15（调用者保存的临时寄存器，窗口 ±0x400 字节内完全没出现过，活跃区间不会跨过这里）
    return next((r for r in (17, 16, 15, 14, 13, 12, 11, 10, 9) if not used >> r & 1), None)


def chunks_of(ctx, bundle):
    return ctx.k12.code(bundle)


_PRETTY = re.compile(r"^((?:(?:virtual|static|inline|const)\s+)*[\w:<>\*&\s,]*?)([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)::(~?[A-Za-z_]\w*)\((.*)\)(?:\s+const)?$")


def _split_params(text):
    out, depth, cur = [], 0, ""
    for ch in text:
        if ch in "<(":
            depth += 1
        elif ch in ">)":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def signature_pins(ctx, bundle, eng, plain, base, raw):
    """按函数里引用的 __PRETTY_FUNCTION__ 串（"virtual bool Block::init(IOService *, IOMFBSoCProfile *, …)"）给参数定类型：
    this（虚/普通成员函数）= 签名里的类，`T *` 形参 = T。T 是 OSObject 类（12 里有元类）或私有非 OSObject 类（plain）才钉。
    返回 {函数 12 地址: {参数下标: 类名}}。串所在函数 = 引用它的 adrp+add 前最近的函数入口。"""
    import bisect
    from patches.lib.epitaxy.classes.objects import _sections, section_of
    k12, reg = ctx.k12, ctx.reg
    stub = k12.stub(bundle)
    sec = _sections(k12)
    strings = {}
    for a in k12.kc.references(stub):
        if section_of(sec, a) != "__TEXT.__cstring":
            continue
        t = k12.kernel.read(a, 400).split(b"\0")[0].decode("latin1")
        m = _PRETTY.match(t) if "::" in t and "(" in t else None
        if m:
            strings[a] = (t, m.group(2), m.group(3), m.group(4), m.group(1))
    if not strings:
        return {}, {}
    starts = sorted(f for f in eng.entries if base <= f < base + len(raw))
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    owner = {}                                                    # 串地址 → 引用它的函数集合
    for i in map(int, np.nonzero((w[:-1] & 0x9f000000) == 0x90000000)[0]):
        x, y = int(w[i]), int(w[i + 1])
        if (y & 0xff800000) != 0x91000000 or (y >> 5) & 31 != x & 31:
            continue
        imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
        if imm & 0x100000:
            imm -= 0x200000
        t = ((base + i * 4) & ~0xfff) + (imm << 12) + ((y >> 10) & 0xfff)
        if t in strings:
            j = bisect.bisect_right(starts, base + i * 4) - 1
            if j >= 0:
                owner.setdefault(t, set()).add(starts[j])
    # 私有类名 → plain 虚表：自有方法的签名串所在函数是某张 plain 虚表的槽函数
    alias = dict(PORT.PLAIN_ALIASES.get(bundle, {}))
    for vt, name in plain.items():
        slots = set(data.slot_targets(k12.kernel, vt, 64))
        for a, (t, cls, meth, params, rtxt) in strings.items():
            if owner.get(a, set()) & slots and cls.split("::")[-1] not in alias and not reg.size12(cls.split("::")[-1]):
                alias.setdefault(cls.split("::")[-1], name)

    def resolve(tn):
        tn = re.sub(r"\b(const|struct|class)\b", "", tn).replace("*", "").replace("&", "").strip().split("::")[-1]
        if tn in alias:
            return alias[tn]
        return tn if tn and reg.size12(tn) else None
    pins = {}
    rpins = {}
    cand = {}
    for a, (t, cls, meth, params, rtxt) in strings.items():
        fs = owner.get(a, set())
        if len(fs) != 1:
            continue
        f = next(iter(fs))
        static = bool(re.match(r"^(?:\w+\s+)*static\s", t))
        ps = _split_params(params) if params.strip() not in ("", "void") else []
        want = {}
        if not static:
            c = resolve(cls)
            if c:
                want[0] = c
        for k, ptxt in enumerate(ps):
            if "*" not in ptxt:
                continue
            c = resolve(ptxt)
            r = k + (0 if static else 1)
            if c and r < ARGS:
                want[r] = c
        for r, c in want.items():                                      # 同一函数引用了几条不同函数的签名串（如 start_hardware 里引用 interruptFilter 的名字）：
            cand.setdefault(f, {}).setdefault(r, set()).add(c)         # 同一参数下标给出不同类 = 无法判断，不钉
        rt = re.sub(r"\b(virtual|static|inline)\b", "", rtxt)
        if "*" in rt:                                                  # 返回 `T *`：调用结果按 T 推
            c = resolve(rt)
            if c:
                rpins[f] = c
    for f, regs in cand.items():
        for r, cs in regs.items():
            if len(cs) == 1:
                pins.setdefault(f, {})[r] = next(iter(cs))
    return pins, rpins


@per_kernel(None)
def _pointer_targets(k12):
    """全部链式指针槽的目标，按 pointer_slots 的遍历次序。"""
    return np.uint64(BASE) | qwords(k12.kernel, np.fromiter(k12.kc.pointer_slots(), np.uint64)) & np.uint64(0xfffffffff)      # va_of


def _static_vtables(k12, own_vts, lo, hi):
    """kext 数据里被链式指针直接指向的虚表（全局对象在数据段里静态初始化，代码里没有取它的 adrp+add+add）→ {起点: 槽数}，
    只收槽全指向本 kext 代码的（kext 私有的非 OSObject 类）。窗口取已知虚表的范围前后各 0x10000。"""
    if not own_vts:
        return {}
    known = k12.kernel.__dict__.setdefault("_static_vtables", {})
    key = frozenset(own_vts), lo, hi                              # 同一个 kext 每轮推断都来问一遍
    if key not in known:
        known[key] = _find_static_vtables(k12, own_vts, lo, hi)
    return dict(known[key])


def _find_static_vtables(k12, own_vts, lo, hi):
    wlo, whi = min(own_vts) - 0x10000, max(own_vts) + 0x10000
    out = {}
    targets = _pointer_targets(k12)
    for t in targets[(targets >= wlo) & (targets <= whi)].tolist():
        if t - 0x10 not in own_vts and t - 0x10 not in out:
            n = data.vtable_extent(k12.kernel, t - 0x10)
            if n and all(lo <= x < hi for x in data.slot_targets(k12.kernel, t - 0x10, n)):
                out[t - 0x10] = n
    return out


def build_engine(ctx, bundle, chunks=None):
    """建好种子的引擎（未求解）。chunks 缺省 = 12 里该 kext 的代码。"""
    k12, reg = ctx.k12, ctx.reg
    chunks = chunks or k12.code(bundle)
    base, raw = chunks[0]
    code = Code(chunks)
    names13 = ctx.reg.names13
    code.noreturn = {t for t, t13 in ctx.reg.pairs.items() if names13.get(t13) == "___stack_chk_fail"}
    stub = k12.stub(bundle)
    own_vts = data.vtables(k12.kc, stub, k12.kernel) if stub else {}
    named = {v["vt"]: n for n, v in reg.info12.items() if v["vt"] and v["owner"] == bundle}
    plain = {}
    lo, hi = base, base + len(raw)
    for start, n in own_vts.items():
        if start in named or start in reg.vt_name12 or n < 1:
            continue
        slots = data.slot_targets(k12.kernel, start, n)
        if all(lo <= s < hi for s in slots):                    # 槽全指向自己：kext 私有的非 OSObject 类
            plain[start] = f"plain@{start:#x}"
    for start, n in _static_vtables(k12, own_vts, lo, hi).items():                # 静态初始化的全局对象（没有构造函数，取不到 adrp+add+add 形式）
        if start not in named and start not in reg.vt_name12 and start not in plain:
            plain[start] = f"plain@{start:#x}"
            own_vts[start] = n
    eng = Engine(code, reg, _hooks(ctx, bundle, plain))
    for _, t, kind in branch_sites(raw, base):
        if kind == "bl" and lo <= t < hi:
            eng.add_entry(t)
    eng.add_entry(base)
    taken = _address_taken(base, raw)
    for t in taken:
        eng.add_entry(t)
    eng.addr_taken = set(taken)
    for t in ctx.inbound():
        if lo <= t < hi:
            eng.add_entry(t, unknown=True)
    seeds = defaultdict(list)
    others = {n for n, v in reg.info12.items() if v["owner"] in ctx.missing and v["owner"] != bundle}
    subclassed = {c for n in others for c in reg.chain(n)}     # 被别的 A7 kext 的类继承的本 kext 类
    vimpls = defaultdict(set)
    for start, cls in list(named.items()) + list(plain.items()):
        slots = data.slot_targets(k12.kernel, start, reg.info12[cls]["n"] if cls in reg.info12 else own_vts[start])
        mp = reg.slot_map(cls) if cls in reg.info12 else None
        chain = reg.chain(cls) if cls in reg.info12 else [cls]
        for i, f in enumerate(slots):
            if not lo <= f < hi:
                continue
            for a in chain:
                vimpls[(a, i * 8)].add(f)
            intro = next((a for a in reversed(chain) if a in reg.info12 and (reg.n12(a) or 0) > i), cls)
            own_intro = (intro == cls and cls in plain.values()) or (
                reg.info12.get(intro, {}).get("owner") == bundle and not any(c in subclassed for c in reg.chain(intro)[:1]))
            if own_intro and i >= 12:
                nargs = [("o", cls, H)] + [BOT] * (ARGS - 1)
                for r, c in PORT.RECEIVER_SEEDS.get(bundle, {}).get(f, {}).items():          # 人工核实的参数类型
                    nargs[r] = ("o", c, M)
                    eng.pinned.setdefault(f, {})[r] = ("o", c, M)
                seeds[f].append(tuple(nargs))
                eng.newslot.setdefault(f, set()).add(i * 8)
                continue
            args = [("o", cls, H)] + [None] * (ARGS - 1)
            sym = reg.slot_method(cls, i) if cls in reg.info12 else None
            conf = H if mp and i in mp[0] and mp[0][i][1] == H else M
            for r, c in param_types(sym) if sym else ():
                if c and reg.size12(c):
                    args[r] = ("o", c, conf)
            for r, c in PORT.RECEIVER_SEEDS.get(bundle, {}).get(f, {}).items():          # 人工核实的参数类型
                args[r] = ("o", c, M)
                eng.pinned.setdefault(f, {})[r] = ("o", c, M)
            seeds[f].append(tuple(args))
    for start, cls in named.items():                           # 多重继承次级虚表的槽函数：this 是对象内偏移 k 处的子对象指针（offset-to-top = -k）
        for top, targets in data.secondaries(k12.kernel, start, reg.info12[cls]["n"]):
            for f in targets:
                if lo <= f < hi:
                    seeds[f].append((("i", cls, (1 << 64) - top, H),) + (None,) * (ARGS - 1))
    for f, lst in seeds.items():
        eng.add_entry(f)
        for a in lst:
            eng.seeds[f].append(a)
    for start, n in own_vts.items():                          # 元类虚表等其余虚表的槽函数：入口全未知
        for f in data.slot_targets(k12.kernel, start, n):
            if lo <= f < hi and f not in seeds:
                eng.add_entry(f, unknown=True)
    sig, rsig = signature_pins(ctx, bundle, eng, plain, base, raw)
    eng.pinned_ret = dict(rsig)
    eng.pinned_ret.update(PORT.RET_SEEDS.get(bundle, {}))
    for c in PORT.RET_SEEDS.get(bundle, {}).values():
        if c not in plain.values():
            raise ValueError(f"RET_SEEDS: 旧内核里没有私有类 {c}")
    merged = {f: dict(r) for f, r in sig.items()}
    for f, r in PORT.RECEIVER_SEEDS.get(bundle, {}).items():                        # 人工核实的优先于签名串
        merged.setdefault(f, {}).update(r)
    eng.sig_pins = sig
    for f, regs in merged.items():
        if f in seeds and f not in PORT.RECEIVER_SEEDS.get(bundle, {}):               # 虚表槽函数：只补钉，不再另加种子
            for r, c in regs.items():
                eng.pinned.setdefault(f, {}).setdefault(r, ("o", c, M))
            continue
        if f in seeds:
            continue
        args = [None] * ARGS
        for r, c in regs.items():
            if not reg.size12(c) and c not in plain.values() and not c.startswith("plain@heap:"):      # 登记的匿名结构
                raise ValueError(f"RECEIVER_SEEDS: 旧内核里没有类 {c}")
            args[r] = ("o", c, M)
        eng.add_entry(f)
        eng.seeds[f].append(tuple(args))
        eng.pinned.setdefault(f, {}).update({r: a for r, a in enumerate(args) if a is not None})
        seeds[f].append(tuple(args))
        eng.registered.add(f)
        eng.addr_taken.discard(f)
    eng.taken_by_vtable = set(seeds)
    eng.vimpls = {k: sorted(v) for k, v in vimpls.items()}
    eng.addr_taken -= set(seeds)
    eng.plain = plain
    return eng


def reaching(code, pc, reg, limit=48):
    """从 pc 的下一条沿控制流走，走到 reg 被改写为止，依次给出 (地址, 解码)。"""
    todo, seen = [pc + 4], set()
    while todo and len(seen) < limit:
        a = todo.pop()
        if a in seen or code.word(a) is None:
            continue
        seen.add(a)
        d = code.dec(a)
        yield a, d
        k = d[0]
        if k in ("ret", "br", "stop") or k in ("bl", "blr") and reg < 18:
            continue
        if k == "b":
            todo.append(d[1])
            continue
        if k == "mem":
            if d[1] and reg in (d[2], d[3]) or d[10] and reg == d[4]:
                continue
        elif k == "other":
            if reg in d[1]:
                continue
        elif k not in ("bl", "blr", "bcond", "cbz", "tbz") and d[1] == reg:
            continue
        todo.append(a + 4)
        if k in ("bcond", "cbz", "tbz"):
            todo.append(d[-1])


def reached_call(code, pc, reg):
    """从 pc 取到 reg 的值，走到哪条 `blr/br reg`；走不到返回 None。"""
    return next((a for a, d in reaching(code, pc, reg) if d[0] in ("blr", "br") and d[1] == reg), None)


def vcall_heuristic(raw, base):
    """blr 前 6 条里离 blr 最近的 `ldr xN,[xM,#imm≥0x10]` → {ldr 地址: blr 地址}。"""
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    out = {}
    for i in map(int, np.nonzero((w & 0xfffffc1f) == 0xD63F0000)[0]):
        reg = (int(w[i]) >> 5) & 31
        for j in range(i - 1, max(-1, i - 7), -1):
            x = int(w[j])
            if (x & 31) == reg and (x & 0xffc00000) == 0xf9400000:
                if ((x >> 10) & 0xfff) * 8 >= 0x10:
                    out[base + j * 4] = base + i * 4
                break
            if (x & 31) == reg and not (x & 0x7f800000) == 0x29000000 and not (x & 0x3b000000) == 0x39000000:
                break
    return out


def _not_a_shifted_slot(raw, base, site):
    """基址不明的取函数指针是不是可以放心不改（只用于两边 OSObject 槽号一致的 13 以后）：槽 <12 各版不变；
    或者基址不是从「对象 +0」读来的、本身又被当参数传：那是 C 结构里的回调（sysctl_req 之类），虚表指针不会这样用。"""
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    i = (site - base) // 4
    x = int(w[i])
    reg = (x >> 5) & 31
    if ((x >> 10) & 0xfff) < 12 or reg == 31:
        return True
    for j in range(i - 1, max(-1, i - 32), -1):
        y = int(w[j])
        if y == 0xd65f03c0:                                                         # 前一个函数
            break
        if y & 31 == reg and y & 0xffc00000 == 0xf9400000:
            return bool((y >> 10) & 0xfff)
        if y & 31 == reg and y & 0xffe0ffe0 == 0xaa0003e0 and (y >> 16) & 31 < 8:   # mov 基址, 参数
            return True
        if y & 31 == reg and decode(y, base + 4 * j)[0] not in ("mem", "b", "bl", "bcond", "cbz", "tbz", "ret", "br", "stop"):
            return False
    return any(int(y) & 0xffe0fff8 == 0xaa0003e0 and (int(y) >> 16) & 31 == reg for y in w[max(0, i - 6):i + 7])


def _between(table, off, new):
    """旧偏移 off 挪到 new，与前后已定的字段次序不冲突（登记过挪了次序的字段不作参照）。"""
    table = [row for row in table if not _moved(row)]
    before = max((hi - 1 + delta for lo, hi, delta, _ in table if delta is not None and hi <= off), default=-1)
    after = min((lo + delta for lo, hi, delta, _ in table if delta is not None and lo > off), default=1 << 62)
    return before < new < after


def _moved(row):
    return any((a, b - a) == (row[0], row[2]) for rows in PORT.MOVED_FIELDS.values() for a, b, _ in rows)


def _region(table, off, width):
    for lo, hi, delta, conf in table:
        if lo <= off < hi:
            if off + max(width, 1) - 1 >= hi:
                return "span", None
            return delta, conf
    return None, L


def analyze(bundle, ctx=None, inferred=None, memo=None, flow=False):
    """(Plan, 引擎)；引擎留着给回归核对用。inferred：字段集合定出的类型（infer.py），缺省读 prepare 生成的 receivers.json。
    memo：上次分析同一个 kext 留下的（rewrite_flow.Memo）。flow：只要引擎，不出改写方案。"""
    ctx = ctx or _default_ctx()
    k12, reg = ctx.k12, ctx.reg
    chunks = k12.code(bundle)
    out = Plan(bundle)
    if not chunks:
        out.stats = dict(vcall={}, field={})
        return out, None
    base, raw = chunks[0]
    eng = build_engine(ctx, bundle)
    pt12 = eng.ptmf = _ptmf12(ctx)
    if inferred is None:
        from patches.lib.epitaxy.classes.infer import MEMOS, load
        inferred, memo = load(bundle), memo or MEMOS.pop(bundle, None)
    for f, regs in inferred["arg"].items():                   # 优先级最低：人工核实的、签名串的钉在前面，不覆盖
        eng.add_entry(f)
        for r, c in regs.items():
            eng.pinned.setdefault(f, {}).setdefault(r, ("o", c, M))
    eng.load_pins, eng.ret_pins = inferred["load"], inferred["ret"]
    eng.solve(memo)
    covered = set().union(*eng.regions.values()) if eng.regions else set()
    from patches.lib.epitaxy.classes.vslots import function_starts
    after = []                                                # 紧跟在不返回调用后面的函数开头（没有栈帧的小函数也算；跳转表也常放在这里，表项是小偏移，高字节 0 或 0xff）
    for lo_, raw_ in chunks:
        w_ = np.frombuffer(raw_[:len(raw_) // 4 * 4], dtype="<u4")
        for i in map(int, np.nonzero((w_[:-1] >> 26) == 37)[0]):
            a_, d_ = lo_ + 4 * i, eng.code.dec(lo_ + 4 * i)
            n_ = eng.code.dec(a_ + 4)
            if d_[0] == "stop" and n_[0] != "stop" and eng.code.word(a_ + 4) >> 24 not in (0, 0xff) and eng.code.word(a_ + 4) != 0xd503201f:
                after.append(a_ + 4)
    for s in after:
        if s not in covered and s not in eng.entries:
            eng.add_entry(s)
            eng.run(s)
            covered |= eng.regions[s]
    for s in function_starts(k12, bundle):                    # 没有入口能到的代码（经数据表取地址的函数等）：全未知状态补跑
        if s not in covered and s not in eng.entries:
            eng.run(s)
            covered |= eng.regions[s]
    if flow:
        return None, eng
    code = eng.code
    plain = eng.plain

    # ---- 虚调用
    vstat = Counter()
    unmapped = []                                                    # 接收者知道、槽没有映射的
    deferred = []                                             # 接收者类型推不出的取槽：全部定完后按"本 kext 的接收者先验"再试
    for pc in sorted(eng.slot_sites):
        ctxs = eng.slot_sites[pc]
        word = code.word(pc)
        d = code.dec(pc)
        call = eng.calls.get(pc)
        offs = sorted({o for _, o, _ in ctxs})
        classes = {c for c, _, _ in ctxs}
        if call is None and classes == {None}:                 # 两条路各取各的槽、汇合后共用一个 blr：类型流在汇合处丢了 ldr 的地址，自己沿控制流找
            call = reached_call(code, pc, d[2])
        if None in classes and call is None and classes == {None}:
            continue                                          # 类型不明、又没被调用的 [p,#0]→[,#off] 读：不是虚调用
        vstat["sites"] += 1
        if pc in PORT.SITE_SEEDS:
            ctxs, classes = [(PORT.SITE_SEEDS[pc], offs[0], M)], {PORT.SITE_SEEDS[pc]}
        if None in classes:
            deferred.append((pc, offs, call, word, d))
            continue
        cls = None
        for c in classes:
            cls = c if cls is None else reg.lca(cls, c)
        conf_v = min(c for _, _, c in ctxs)
        if cls is None:
            out.unknown.append(dict(address=pc, kind="vcall", off=offs[0], call=call,
                                    reason=f"不同上下文接收者无公共基类：{sorted(classes)}"))
            vstat["unknown"] += 1
            continue
        first = d[5]
        if d[7] not in ("uimm", "imm9", "pair") or first % 8 or first != offs[0]:
            out.unknown.append(dict(address=pc, kind="vcall", off=first, call=call, receiver=cls, reason=f"取槽指令形式 {d[7]} 不认"))
            vstat["unknown"] += 1
            continue
        if cls in plain.values() or cls.startswith("plain@0x"):
            mp, n12, note = None, None, "kext 私有非 OSObject 类，原样搬"
        else:
            sm = reg.slot_map(cls)
            if sm is None and all(o // 8 < 12 for o in offs) and reg.derives(cls, "OSObject"):
                sm = ({i: (i, H) for i in range(12)}, 12, 12, "OSObject 派生类的槽 <12 不变（虚表没有找到，只看 OSObject 公共槽）")
            if sm is None:                                             # 本类虚表没找到（没有构造序列写它）：祖先里第一个有映射、且槽号在其范围内的类
                for anc in reg.chain(cls)[1:]:
                    a = reg.slot_map(anc)
                    if a:
                        ext = {i: a[0][i] for i in a[0]}
                        for o in offs:                                 # 超出祖先槽数的是本类新增槽：接在祖先 13 虚表之后（把握中等）
                            if o // 8 >= a[1]:
                                ext[o // 8] = (a[2] + o // 8 - a[1], M)
                        sm = (ext, max(a[1], max(o // 8 for o in offs) + 1), a[2], f"{cls} 虚表未找到，按祖先 {anc}：{a[3]}")
                        break
            if sm is None and cls not in reg.info12 and cls[:2] == "IO" and "@" not in cls:
                # 内核里签名串出现、但没登记虚表的 OSObject 派生小类（IONotifier 等）：只有统一位移
                hi_ = max(o // 8 for o in offs) + 1
                sm = ({i: (i if i < 12 else i + PORT.SLOT_SHIFT, M) for i in range(hi_)}, hi_, hi_ + PORT.SLOT_SHIFT, f"{cls} 未登记，按 OSObject 规则（≥12 +{PORT.SLOT_SHIFT}）")
            if sm is None:
                out.unknown.append(dict(address=pc, kind="vcall", off=first, call=call, receiver=cls, reason=f"{cls} 没有 12→13 槽映射"))
                vstat["unknown"] += 1
                continue
            mp, n12, _, note = sm
        slots12 = [o // 8 for o in offs]
        if d[7] == "pair":
            slots12 = [first // 8, first // 8 + 1]
        new = []
        bad = lost = None
        conf = conf_v
        for s in slots12:
            if mp is None:
                new.append(s)
                continue
            if s >= n12:
                # 推断出的类太宽（槽号超出它的虚表）：真实对象是它的子类。本 kext 里派生自它、虚表覆盖这个槽的类，映射一致就用
                subs = [m for m in (reg.slot_map(n) for n, i in reg.info12.items()
                                    if i.get("owner") == bundle and n != cls and reg.derives(n, cls)) if m and m[1] > s and s in m[0]]
                vals = {m[0][s][0] for m in subs if m[0][s][1] == H} or {m[0][s][0] for m in subs}      # 合成时基类映射是引擎给的，把握只有中
                if len(vals) == 1:
                    new.append(vals.pop())
                    conf = min(conf, M)
                    continue
                bad = f"槽 {s} 超出 {cls} 的 12 虚表（{n12} 槽），推断类型过宽" + (f"，子类映射不一致 {sorted(vals)}" if vals else "")
                break
            if s not in mp:
                bad, lost = f"槽 {s} 在 {cls} 的映射里对不上（{note}）", s
                break
            new.append(mp[s][0])
            conf = min(conf, mp[s][1])
        if bad:
            row = dict(address=pc, kind="vcall", off=first, call=call, receiver=cls, reason=bad)
            if lost is not None and d[7] == "uimm":
                unmapped.append((row, lost, mp, word, d))
            out.unknown.append(row)
            vstat["unknown"] += 1
            continue
        if d[7] == "pair" and new[1] != new[0] + 1:
            out.failures.append(dict(address=pc, kind="vcall", reason=f"ldp 取的两个槽在 13 不再相邻：{slots12}→{new}"))
            vstat["failed"] += 1
            continue
        new_off = new[0] * 8
        nw = word if new_off == first else reencode(word, d, new_off)
        r = Rewrite(pc, word, nw, "vcall", f"{cls}：{note}", CONF[conf], cls, first, new_off, call,
                    f"槽 {slots12[0]}→{new[0]}")
        if nw is None or new_off > 0x7ff8:
            r.new = None
            r.detail += "；新偏移编码不了"
            out.failures.append(r)
            vstat["failed"] += 1
            continue
        out.append(r)
        vstat["determined"] += 1
        vstat["changed"] += r.changed

    # 接收者知道、基类的槽没有映射：近亲在同样的位置取哪个槽。说法一致，且有两处作证，或者夹在相邻的已定槽之间，才用
    said = defaultdict(list)
    for row, s, mp, *_ in unmapped:
        home = next((c for c in reversed(reg.chain(row["receiver"])) if (reg.n12(c) or 0) > s), None)
        row["home"], there = home, ctx.twin(bundle).slot(row["address"])
        if there is not None and home and not reg.ported(home) and s not in PORT.GONE_SLOTS.get(home, ()):
            said[home, s].append(there // 8)
    for row, s, mp, word, d in unmapped:
        home, votes = row["home"], said.get((row["home"], s), ())
        if len(set(votes)) != 1:
            continue
        j, around = votes[0], [mp[k][0] for k in (max((k for k in mp if k < s), default=None), min((k for k in mp if k > s), default=None)) if k is not None]
        if any(to == j for i, (to, _) in mp.items() if i != s) or len(votes) < 2 and not (len(around) == 2 and around[0] < j < around[1]):
            continue
        nw = word if j == s else reencode(word, d, 8 * j)
        if nw is None:
            continue
        out.unknown.remove(row)
        out.append(Rewrite(row["address"], word, nw, "vcall", f"{row['receiver']}：近亲在 {len(votes)} 处取 {home} 的这个槽，说法一致", CONF[M], row["receiver"], 8 * s, 8 * j,
                           row["call"], f"槽 {s}→{j}"))
        vstat["unknown"] -= 1
        vstat["determined"] += 1
        vstat["changed"] += j != s

    # 接收者推不出：候选类 = 本 kext 自己的类 + 本 kext 里已定出的接收者类（驱动里没类型的对象几乎都是这些类的对象，
    # 不会是任意内核类）。候选对这个槽的 12→13 映射一致就用（把握 medium），不一致留 unknown。
    needs = lambda b: ctx.k12.kexts.get(b, {}).get("OSBundleLibraries", {})
    within = [n for n, i in reg.info12.items() if i.get("owner") in (None, bundle, "kernel") or i["owner"] in needs(bundle) or bundle in needs(i["owner"])]    # 它依赖的和依赖它的
    cands = {r.receiver for r in out if r.kind == "vcall" and r.receiver and not r.receiver.startswith("plain@")}
    cands |= {n for n, i in reg.info12.items() if i.get("owner") == bundle}
    native = ctx.twin(bundle).native
    if deferred:
        maps = [m for m in (reg.slot_map(n) for n in sorted(cands)) if m]
        told_here = defaultdict(list)                       # 旧槽 → 这个 kext 里原生对照定出来的新槽
        for pc, _, _, _, d in deferred if native else ():
            there = ctx.twin(bundle).slot(pc)
            if there is not None and d[7] == "uimm" and d[5] % 8 == 0:
                s = d[5] // 8
                told_here[s].append((native.receiver_slot(reg, cands, s, there // 8) or native.receiver_slot(reg, within, s, there // 8), pc))
        told_at = {pc: j for rows in told_here.values() for j, pc in rows if j}
        for pc, offs, call, word, d in deferred:
            first = d[5]
            why = "接收者类型推不出"
            if d[7] == "uimm" and first % 8 == 0 and first == offs[0]:
                s = first // 8
                vals = {m[0][s][0] for m in maps if m[1] > s and s in m[0] and m[0][s][1] == H}      # 只看高把握的映射：中等把握的类（IOSurface 等推出来的 +2）不拿来否决
                if not vals:
                    vals = {m[0][s][0] for m in maps if m[1] > s and s in m[0]}
                split = len({m[0][s][0] for m in maps if m[1] > s and s in m[0]}) > 1       # 有任何一个候选类（不论把握）不同意，就不算"一致"，进账本
                guessed = split
                if len(vals) > 1:                                  # 仍不一致：猜它是 IOService 子类（驱动里没类型的对象多数是），按 IOService 映射——这是猜测，不是推断，单独计数
                    io = reg.slot_map("IOService")
                    if io and s in io[0] and io[0][s][0] in vals:
                        vals = {io[0][s][0]}
                theirs = ctx.twin(bundle).slot(pc)
                if native:
                    told, same = told_at.get(pc), {j for j, _ in told_here[s]}
                    if theirs is None and not vals and len(told_here[s]) > 1 and len(same) == 1:       # 这一处没对上，但别处取同一槽的说法都一样，本 kext 的类又都没有这一槽
                        told = same.pop()
                    if told is not None:
                        vals, guessed = {told}, False
                    elif theirs is not None and vals and native.contradicts(reg, cands, s, theirs // 8, vals):     # 候选类说法一致，但苹果自己编的取的是别的槽
                        vals = vals | {theirs // 8}
                elif theirs is not None and theirs // 8 in {m[0][s][0] for m in maps if m[1] > s and s in m[0]}:       # 近亲同一条指令取的槽，正好是候选之一
                    vals, guessed = {theirs // 8}, False
                if len(vals) == 1:
                    new_off = vals.pop() * 8
                    nw = word if new_off == first else reencode(word, d, new_off)
                    if nw is not None and new_off <= 0x7ff8:
                        out.append(Rewrite(pc, word, nw, "vcall", "猜测：候选类映射不一致，取多数规则" if guessed else "接收者推不出：本 kext 候选类映射一致",
                                           CONF[M], None, first, new_off, call, f"槽 {s}→{new_off // 8}"))
                        vstat["prior"] += 1
                        vstat["guessed"] += guessed
                        vstat["changed"] += new_off != first
                        continue
                    why = "先验映射的新偏移编码不了"
                elif vals:
                    why = f"接收者推不出，候选类映射不一致 {sorted(vals)}"
                else:
                    # 候选类的虚表都没这么长：真实接收者是更大的类（accelerator/userclient 家族）。放宽到全部已登记类（只看高把握映射），一致才用
                    wide = {m[0][s][0] for m in (reg.slot_map(n) for n in reg.info12) if m and m[1] > s and s in m[0] and m[0][s][1] == H}
                    if len(wide) == 1:
                        new_off = wide.pop() * 8
                        nw = word if new_off == first else reencode(word, d, new_off)
                        if nw is not None and new_off <= 0x7ff8:
                            out.append(Rewrite(pc, word, nw, "vcall", "接收者推不出：全部已登记类映射一致", CONF[M], None, first, new_off, call,
                                               f"槽 {s}→{new_off // 8}"))
                            vstat["prior"] += 1
                            vstat["changed"] += new_off != first
                            continue
                    why = "接收者推不出，候选类里没有这个槽"
            out.unknown.append(dict(address=pc, kind="vcall", off=offs[0], call=call, reason=why, source=eng.unknown_src.get(pc)))
            vstat["unknown"] += 1

    # 只在 blr/br 处看见、基址不明但形状像虚调用的站点
    heur = vcall_heuristic(raw, base)
    seen_ldr = set(eng.slot_sites)
    covered = set().union(*eng.regions.values()) if eng.regions else set()
    for pc, kind_ldr, kind in eng.indirect:
        prev = [a for a, b in heur.items() if b == pc]
        if kind in ("unk", "a") and prev and prev[0] not in seen_ldr and PORT.SPLIT_OLD and _not_a_shifted_slot(raw, base, prev[0]):
            seen_ldr.add(prev[0])
        if kind in ("unk", "a") and prev and prev[0] not in seen_ldr:
            out.unknown.append(dict(address=prev[0], kind="vcall", call=pc, off=None, reason="基址来源不明（形状像虚调用）"))
            vstat["unknown_shape"] += 1
            seen_ldr.add(prev[0])
    for a, b in heur.items():
        if a not in seen_ldr and a not in covered:
            out.unknown.append(dict(address=a, kind="vcall", call=b, off=None, reason="不在任何已分析函数的可达范围"))
            vstat["unreached"] += 1
    # 上面都没定下来的（类型只推到 OSObject、基址来源不明）：原生代码同一处取哪个槽，能唯一对上就用
    for row in [u for u in out.unknown if u["kind"] == "vcall"] if native else ():
        pc, there = row["address"], ctx.twin(bundle).slot(row["address"])
        word, d = code.word(pc), code.dec(pc)
        if there is None or d[7] != "uimm" or d[5] % 8:
            continue
        s = d[5] // 8
        j = native.receiver_slot(reg, cands, s, there // 8) or native.receiver_slot(reg, within, s, there // 8)
        nw = j and (word if j == s else reencode(word, d, 8 * j))
        if nw:
            out.unknown.remove(row)
            out.append(Rewrite(pc, word, nw, "vcall", "接收者不明：原生代码同一处取这个槽", CONF[M], None, 8 * s, 8 * j, row.get("call"), f"槽 {s}→{j}"))
            vstat["prior"] += 1
            vstat["changed"] += j != s
    vstat["heuristic"] = len(heur)
    vstat["heuristic_vt"] = sum(1 for a in heur if a in eng.slot_sites)
    vstat["heuristic_fptr"] = len(heur) - vstat["heuristic_vt"] - vstat["unknown_shape"] - vstat["unreached"]

    # ---- 成员函数指针（ptmf）里的虚函数偏移立即数：mov w1,#偏移; mov w2,#奇数（=虚）; bl _ptmf2ptf
    # 取槽改写只认 ldr 取虚表；这种立即数是"这个类 vtable 的第几槽"，13 里槽下标变了就会调到别的虚函数。
    # 例：SmartIO 的 0x34b8 不在门里时 runAction(this->vt[0x108])，12 里 0x108 是自己，13 里自己挪到 0x110，
    # 不改会跳进同类的另一个虚函数、立刻返回 1，命令根本没发出去。
    if pt12:
        cands_p = {r.receiver for r in out if r.kind == "vcall" and r.receiver and not r.receiver.startswith("plain@")}
        cands_p |= {n for n, i in reg.info12.items() if i.get("owner") == bundle}
        maps_p = [m for m in (reg.slot_map(n) for n in sorted(cands_p)) if m]
        for cbase, cw in code.chunks:
            for k in np.nonzero((cw & 0xfc000000) == 0x94000000)[0]:
                pc = cbase + 4 * int(k)
                w = int(cw[k])
                imm26 = w & 0x3ffffff
                tgt = pc + 4 * (imm26 - (1 << 26) if imm26 & 0x2000000 else imm26)
                if tgt not in pt12:
                    continue
                mov1 = mov2 = None
                for back in range(1, 9):
                    a = pc - 4 * back
                    x = code.word(a)
                    if x is None or (x & 0xfc000000) in (0x94000000, 0x14000000) or x == 0xd65f03c0:
                        break
                    v1, v2 = _mov_w(x & 0x7fffffff, 1), _mov_w(x & 0x7fffffff, 2)          # movz 或 orr wzr,#位图 形式都认
                    if v1 is not None and mov1 is None:
                        mov1 = (a, x, v1)
                    if v2 is not None and mov2 is None:
                        mov2 = (a, x, v2)
                if mov2 and mov2[2] % 2 == 0:
                    continue                                       # 非虚
                if not mov1 or not mov2:
                    out.unknown.append(dict(address=pc, kind="ptmf", off=0, call=pc, reason="成员函数指针的偏移不是就近的立即数"))
                    continue
                vstat["ptmf_sites"] += 1
                off_old = mov1[2]
                if off_old % 8 or off_old < 0x70:
                    continue
                sl = off_old // 8
                vals = {m[0][sl][0] for m in maps_p if m[1] > sl and sl in m[0]}
                this = [v[1] for v in eng.ptmf_this.get(pc, ()) if v and v[0] == "o"]
                if len(vals) != 1 and this and len(this) == len(eng.ptmf_this[pc]):          # 候选类不一致：按参数 0 的实际类型取
                    sub = [reg.slot_map(c) for t in this for c in reg.info12 if reg.derives(c, t)]
                    sub = {m[0][sl][0] for m in sub if m and m[1] > sl and sl in m[0]}       # 抽象类没有虚表：看它的子类
                    vals = sub if len(sub) == 1 else vals
                if len(vals) != 1:
                    out.unknown.append(dict(address=mov1[0], kind="ptmf", off=off_old, call=pc,
                                            reason="成员函数指针的虚槽：候选类映射不一致或没有这个槽 " + str(sorted(vals))))
                    vstat["unknown"] += 1
                    continue
                off_new = vals.pop() * 8
                if off_new == off_old:
                    continue
                nw = 0x52800000 | (off_new << 5) | 1 if off_new < 0x10000 else None
                if nw is None:
                    out.failures.append(dict(address=mov1[0], kind="ptmf", reason=f"新偏移 {off_new:#x} 编码不了"))
                    continue
                out.append(Rewrite(mov1[0], mov1[1], nw, "ptmf", "成员函数指针虚槽：本 kext 候选类映射一致", CONF[M], None,
                                   off_old, off_new, pc, f"槽 {sl}→{off_new // 8}"))
                vstat["ptmf"] += 1

    # ---- 不经对象、直接从某个类的虚表取槽（调父类实现）：adrp+add 虚表头或槽 0，再 ldr [x, #偏移]。合并式那条路由 family_build 在放虚表时改
    for pc in sorted(eng.bases) if PORT.SPLIT_OLD else ():
        d = code.dec(pc)
        if d[0] != "mem" or not d[1] or d[7] != "uimm" or d[6] != 8 or d[8]:
            continue
        for b in eng.bases[pc]:
            if not b or b[0] != "c":
                continue
            head = next((h for h in (b[1], b[1] - 16) if h in reg.vt_name12), None)
            if head is None or b[1] + d[5] < head + 16:
                continue
            cls, slot = reg.vt_name12[head], (b[1] + d[5] - head - 16) // 8
            sm = reg.slot_map(cls)
            vstat["static"] += 1
            if not sm or slot not in sm[0]:
                out.unknown.append(dict(address=pc, kind="vcall", off=d[5], call=None, receiver=cls, reason=f"固定虚表的槽 {slot} 没有映射"))
                vstat["unknown"] += 1
                continue
            new, conf = sm[0][slot]
            new_off = d[5] + 8 * (new - slot)
            out.append(Rewrite(pc, code.word(pc), reencode(code.word(pc), d, new_off), "vcall", f"固定虚表 {cls}：{sm[3]}", CONF[conf], cls, d[5], new_off,
                               None, f"槽 {slot}→{new}"))
            vstat["changed"] += new != slot

    # ---- 字段
    fstat = Counter()
    layouts = {}

    def lay(cls):
        if cls not in layouts:
            layouts[cls] = (None, None) if cls is None or cls.startswith("plain@") else reg.layout(cls)
        return layouts[cls]

    # 布局表里没定论的偏移：看近亲同一条指令访问哪里。同一个字段在本 kext 各处读出来的都一样才算；
    # 字段不换先后，落不进前后两段已定字段之间的是两边没对齐，不算数
    twin, seen_moves = ctx.twin(bundle), {}
    for pc, uses in [*((pc, [(c, off) for c, off, *_ in v]) for pc, v in eng.field_sites.items()),
                     *((pc, [(c, off) for c, off, *_ in v]) for pc, v in eng.reg_sites.items())]:
        there = twin.sites.get(pc)
        for c, off in uses if there else ():
            table, via = lay(c)
            if table and off == there[2] and _between(table, off, there[3]):
                seen_moves.setdefault((via, off), Counter())[there[3] - off] += 1

    solid = {k: next(iter(v)) for k, v in seen_moves.items() if len(v) == 1 and v.total() > 1}          # 两处以上作证的字段再当一次边界
    for (via, off), moves in seen_moves.items():
        if len(moves) > 1:
            table = [(o, o + 1, d, M) for (at, o), d in solid.items() if at == via]
            for d in [d for d in moves if not _between(table, off, off + d)]:
                del moves[d]

    def region(cls, off, width):
        table, via = lay(cls)
        delta, conf = _region(table, off, width)
        if not isinstance(delta, int) and len(seen_moves.get((via, off), ())) == 1:
            return next(iter(seen_moves[via, off])), M
        if delta is None:
            sure = [(o, o + 1, next(iter(v))) for (at, o), v in seen_moves.items() if at == via and len(v) == 1]       # 前后两处已定的位移相同：夹在中间的一样
            sure += [row[:3] for row in table if row[2] is not None and not _moved(row)]
            before = max((x for x in sure if x[1] <= off), key=lambda x: x[1], default=None)
            after = min((x for x in sure if x[0] >= off + width), key=lambda x: x[0], default=None)
            if (via, off) not in seen_moves and before and after and before[2] == after[2] and any(at == via for at, _ in seen_moves):
                return before[2], M
        return delta, conf

    for pc in sorted(eng.field_sites):
        word, d = code.word(pc), code.dec(pc)
        decisions = {}
        inner = {next(((k, off, PORT.INNER_FIELDS[k][off]) for k in (reg.chain(cls) if cls and not cls.startswith("plain@") else ()) if off in PORT.INNER_FIELDS.get(k, ())), None)
                 for cls, off, *_ in eng.field_sites[pc]} if PORT.INNER_FIELDS else {None}
        if inner != {None}:                                                  # 字段搬进了对象指着的另一块内存
            fstat["sites"] += 1
            words = chain_words(word, d, next(iter(inner))[2], pick_scratch(code, pc)) if len(inner) == 1 else None
            if words is None:
                out.failures.append(dict(address=pc, kind="field", reason=f"经指针改写不了：{sorted(map(str, inner))}"))
                fstat["failed"] += 1
                continue
            via, off, path = next(iter(inner))
            out.append(Rewrite(pc, word, None, "field", f"{via} 的 {off:#x} 改经 {'→'.join(map(hex, path))}，走跳板", CONF[M], via, off, path[-1], tramp=words))
            fstat["tramp"] += 1
            continue
        for cls, off, width, bk, conf_b in eng.field_sites[pc]:
            table, via = lay(cls)
            if not table:
                continue
            delta, conf_t = region(cls, off, width if d[0] == "mem" else 1)
            decisions.setdefault((delta, via), []).append((cls, off, min(conf_b, conf_t if conf_t is not None else L)))
        if not decisions:
            continue
        fstat["sites"] += 1
        if len(decisions) > 1 and len({k[0] for k in decisions}) == 1 and next(iter(decisions))[0] not in (None, "span"):    # 依据类不同但位移一样：不冲突
            first_key = min(decisions, key=str)
            decisions = {first_key: [x for v in decisions.values() for x in v]}
        if len(decisions) > 1:
            out.failures.append(dict(address=pc, kind="field", reason=f"同一指令在不同上下文里改法不同：{sorted(map(str, decisions))}"))
            fstat["failed"] += 1
            continue
        (delta, via), items = next(iter(decisions.items()))
        cls, off = items[0][0], items[0][1]
        conf = min(c for _, _, c in items)
        if delta == "span":
            out.failures.append(dict(address=pc, kind="field", receiver=cls, off=off, reason=f"访问跨越 {via} 的平移区间边界"))
            fstat["failed"] += 1
            continue
        if delta is None and (via, off) in DELETED_FIELDS and d[0] == "mem" and not d[1]:
            out.append(Rewrite(pc, word, 0xd503201f, "field", f"{via} 的 {off:#x} 在 13 里已删：写入改 nop", CONF[M], cls, off, None))
            fstat["deleted"] += 1
            continue
        if delta is None:
            out.field_unknown.append(dict(address=pc, receiver=cls, via=via, off=off,
                                          reason=f"{via} 的 {off:#x} 在 13 里已删或未核对"))
            fstat["unknown"] += 1
            continue
        new_off = off + delta
        if new_off == off:
            fstat["unchanged"] += 1
            if conf < H:
                fstat["unchanged_unverified"] += 1
            out.append(Rewrite(pc, word, word, "field", f"{cls} 经 {via} 表：不变", CONF[conf], cls, off, off))
            continue
        nw = reencode(word, d, new_off) if d[0] in ("mem", "addi") else None
        r = Rewrite(pc, word, nw, "field", f"{cls} 经 {via} 表：{off:#x}→{new_off:#x}", CONF[conf], cls, off, new_off)
        if nw is None:
            tw = tramp_words(word, d, new_off, pick_scratch(code, pc)) if d[0] in ("mem", "addi") else None
            if tw:
                r.tramp = tw
                r.detail = "偏移放不进原指令，走跳板"
                out.append(r)
                fstat["tramp"] += 1
                continue
            alt = to_unscaled(word, d, new_off)
            r.detail = "编码不了" + (f"；可改 ldur 形式 {alt:#010x}" if alt else "")
            out.failures.append(r)
            fstat["failed"] += 1
            continue
        out.append(r)
        fstat["changed"] += 1
    for pc, spans in sorted(eng.field_spans.items()):
        word, d, shifts, first = code.word(pc), code.dec(pc), set(), None
        for cls, moff, eff in spans:
            table, via = lay(cls)
            if not table:
                continue
            a, _ = _region(table, moff, 1)
            b, _ = _region(table, eff, 1)
            shifts.add(b - a if isinstance(a, int) and isinstance(b, int) else None)
            if a != b and first is None:
                first = (cls, moff, eff, via)
        if first is None:
            continue
        cls, moff, eff, via = first
        # 指针本身是“对象 + moff”，取指针的那条已按 moff 的位移改过；这里只补上两个位移的差
        shift = next(iter(shifts)) if len(shifts) == 1 else None
        nw = None
        old = (-d[3] if d[4] else d[3]) if d[0] == "addi" else d[5] if d[0] == "mem" and d[7] in ("uimm", "imm9") else None
        if (PORT.SPLIT_OLD or PORT.STEPS) and shift is not None and old is not None and pc not in eng.field_sites:
            nw = reencode(word, d, old + shift) or to_unscaled(word, d, old + shift)
        if nw is None:
            out.failures.append(dict(address=pc, kind="field", receiver=cls,
                                     reason=f"经成员指针 {moff:#x} 访问 {eff:#x}，跨越 {via} 的平移区间"))
            fstat["span_failed"] += 1
            continue
        out.append(Rewrite(pc, word, nw, "field", f"{cls} 经 {via} 表：内嵌指针 {moff:#x}，{eff:#x} 相对它再移 {shift:#x}", CONF[M], cls, old, old + shift))
        fstat["span_changed"] += 1
    # ---- 常量放在寄存器里的字段偏移：mov wN,#偏移; ldr/str [对象, xN] 或 add xD,对象,xN（偏移超过 uimm 上限时编译器这样写）
    # 改 mov 的立即数；同一个 mov 的每个使用点都必须要求同样的位移，还被别的用途读到就报失败。
    done_mov = {r.address for r in out}
    by_mov = {}
    for pc in sorted(eng.reg_sites):
        for cls, val, idx, conf_b in eng.reg_sites[pc]:
            table, via = lay(cls)
            if not table or not 0 < val < 1 << 32:
                continue
            delta, conf_t = region(cls, val, 1)
            if delta == 0:
                fstat["reg_unchanged"] += 1
            mov = None
            for back in range(1, 160):
                a = pc - 4 * back
                if not code.contains(a):
                    break
                if code.dec(a)[0] in ("movz", "other") and _const_at(code, a, idx)[0] == val:
                    mov = a
                    break
            for window in (64, 160):                               # 循环里递增的偏移：mov xN,#起点 … add xN,xN,#步长；出了循环还在用的离得远些
                if mov is not None:
                    break
                near = [pc + 4 * k for k in range(-window, 65) if code.contains(pc + 4 * k)]
                steps = [code.dec(a)[3] for a in near if code.dec(a)[0] == "addi" and code.dec(a)[1] == idx == code.dec(a)[2] and not code.dec(a)[4]]
                starts_ = [(a, _mov_w(code.word(a) & 0x7fffffff, idx)) for a in near if a < pc and code.dec(a)[0] == "movz"]
                starts_ = [a for a, v0 in starts_ if v0 is not None and any(st and val > v0 and (val - v0) % st == 0 for st in steps)]
                mov = starts_[-1] if starts_ else None
            if mov is None:
                if delta != 0:
                    out.failures.append(dict(address=pc, kind="field", receiver=cls, off=val, reason=f"寄存器偏移 {val:#x} 找不到 mov"))
                continue
            by_mov.setdefault(mov, []).append((delta, cls, via, val, idx, pc, min(conf_b, conf_t if conf_t is not None else L)))
    # 几条路各自 mov 不同的偏移、汇合后共用一条访问：类型流在汇合处只剩"不是常量"，从每条 mov 往后走来找
    for cbase, cw in code.chunks:
        for k in np.nonzero(((cw & 0xffe00000) == 0x52800000) | ((cw & 0xffc003e0) == 0x320003e0))[0]:
            mov = cbase + 4 * int(k)
            idx = int(cw[k]) & 31
            val, movk = _const_at(code, mov, idx) if idx != 31 else (None, None)
            if val is None or not 0x100 <= val < 1 << 32:
                continue
            for pc, _ in reaching(code, movk or mov, idx):
                for cls, use_idx, conf_b in eng.reg_uses.get(pc, ()):
                    if use_idx != idx or any(u[5] == pc for u in by_mov.get(mov, ())):
                        continue
                    table, via = lay(cls)
                    if not table:
                        continue
                    delta, conf_t = region(cls, val, 1)
                    by_mov.setdefault(mov, []).append((delta, cls, via, val, idx, pc, min(conf_b, conf_t if conf_t is not None else L)))
                    fstat["reg_merged"] += 1
    # csel 从两个常量里二选一当偏移：类型流在 csel 处只剩"不是常量"，两条 mov 都要平移
    # （上机：ADBE0 的两个启用计数 0xf38/0xf3a 这样选，漏改后 +1 写进时间戳队列的读下标，刷屏时 data abort）
    for pc in sorted(eng.reg_uses):
        for cls, use_idx, conf_b in eng.reg_uses[pc]:
            table, via = lay(cls)
            sel = _writer(code, pc, use_idx, 64) if table else None
            if sel is None or (code.word(sel) & 0x7fe00c00) != 0x1a800000:
                continue
            for src in {(code.word(sel) >> 5) & 31, (code.word(sel) >> 16) & 31} - {31}:
                mov = _writer(code, sel, src, 40)
                val = _mov_w(code.word(mov) & 0x7fffffff, src) if mov is not None else None
                if val is None or val < 0x100:
                    continue
                delta, conf_t = region(cls, val, 1)
                by_mov.setdefault(mov, []).append((delta, cls, via, val, src, sel, min(conf_b, conf_t if conf_t is not None else L)))
                fstat["reg_csel"] += 1
    for mov, uses in sorted(by_mov.items()):
        deltas = {u[0] for u in uses}
        delta, cls, via, val, idx, use, _ = min(uses, key=lambda u: u[3])
        val, movk = _const_at(code, mov, idx)                      # 循环里递增的偏移：使用点看到的可能是某一轮的值，改的是起点
        if deltas == {0} or mov in done_mov:
            continue
        if len(deltas) > 1:
            out.failures.append(dict(address=mov, kind="field", reason=f"同一个 mov 的使用点位移不同：{sorted(map(str, deltas))}"))
            continue
        if delta is None:
            out.field_unknown.append(dict(address=mov, receiver=cls, via=via, off=val, reason=f"{via} 的 {val:#x} 在 13 里已删或未核对"))
            fstat["unknown"] += 1
            continue
        extra = _other_reads(code, movk or mov, idx, {u[5] for u in uses})
        loop = _loop_end(code, mov, idx, val, delta, extra, [u[5] for u in uses], lambda at: region(cls, at, 1)[0]) if extra and not movk else None
        if loop:
            out.extend(Rewrite(a, old, new, "field", f"{cls} 经 {via} 表：{val:#x}→{val + delta:#x}（循环里递增的偏移，起点终点一起改）",
                               CONF[min(u[6] for u in uses)], cls, val, val + delta, use) for a, old, new in loop)
            fstat["reg_loop"] += 1
            continue
        if extra:
            out.failures.append(dict(address=mov, kind="field", reason=f"mov 立即数 {val:#x} 还被 {[hex(x) for x in extra]} 用到"))
            continue
        words = _set_const(code, mov, movk, idx, val + delta)
        if words is None:
            out.failures.append(dict(address=mov, kind="field", receiver=cls, off=val, reason=f"新偏移 {val + delta:#x} 编码不了"))
            continue
        out.extend(Rewrite(a, old, new, "field", f"{cls} 经 {via} 表：{val:#x}→{val + delta:#x}（mov 立即数作寄存器偏移）",
                           CONF[min(u[6] for u in uses)], cls, val, val + delta, use) for a, old, new in words)
        fstat["reg_changed"] += 1

    # ---- 接收者推不出的大偏移字段访问：按 kext 范围的先验平移（FIELD_PRIOR）
    fp = PORT.FIELD_PRIOR.get(bundle)
    if fp:
        deltas = {_region(reg.layout(c)[0], fp["lo"], 8)[0] for c in fp["classes"]}
        if len(deltas) != 1 or not isinstance(next(iter(deltas)), int):
            raise ValueError(f"FIELD_PRIOR {bundle}: 候选类在 {fp['lo']:#x} 处位移不一致 {deltas}")
        delta = next(iter(deltas))
        fp_table = lay(fp["classes"][0])[0]
        known = set(eng.field_sites) | {r.address for r in out}
        lo, hi = fp["lo"], fp["hi"]
        pstat = Counter()
        why = f"{bundle} 内偏移 ≥{lo:#x} 的访问只可能是 {fp['classes'][0]} 一族（kext 内已知接收者的 ≥{lo:#x} 访问全是这几个类），统一 {delta:+d}"

        def _from_global(pc, rn, base):
            """pc 前面最近一次写 rn 是 adrp（链上只有 add 立即数）→ 全局区访问，不是对象字段。"""
            reg_now = rn
            for back in range(1, 12):
                a = pc - 4 * back
                if a < base or not code.contains(a):
                    return False
                dd = code.dec(a)
                if dd[0] in ("b", "bcond", "cbz", "tbz", "ret", "br", "stop", "bl", "blr"):
                    return False
                if dd[0] == "adrp" and dd[1] == reg_now:
                    return True
                if dd[0] == "addi" and dd[1] == reg_now:
                    reg_now = dd[2]
                    continue
                if dd[0] == "mem" and dd[1] and dd[2] == reg_now:
                    return False
                if dd[0] in ("movz", "movn", "movk", "movr", "addr") and dd[1] == reg_now:
                    return False
                if dd[0] == "other" and reg_now in dd[1]:
                    return False
            return False

        import bisect
        starts_set = set(eng.entries)                          # 没有 bl 调用者的函数（跳表/尾调用才到）不在入口表里：补上"前一条是 ret/b/udf 且本条像序言"的地址
        for base_, raw_ in chunks_of(ctx, bundle):
            prev = None
            for pc_ in range(base_, base_ + len(raw_) // 4 * 4, 4):
                dd_ = code.dec(pc_)
                w_ = code.word(pc_)
                if prev in ("ret", "b", "stop", "br") and (dd_[0] == "addi" and dd_[1] == 31 and dd_[2] == 31 and dd_[4] == 1 or
                                                          dd_[0] == "mem" and dd_[7] == "pairpre" and dd_[4] == 31 or
                                                          dd_[0] == "mem" and dd_[7] == "pre" and dd_[4] == 31):
                    starts_set.add(pc_)
                prev = dd_[0]
        starts = sorted(starts_set)
        this_cache = {}

        def this_regs(pc):
            """pc 所在函数里"x0 的拷贝"寄存器：从函数入口按地址顺序线性扫到第一个 bl/blr/写 x0 的指令为止（条件分支不截断，无条件 b/ret 之后若是同函数的
            乱序代码仍在扫描范围内），期间的 mov xN,x0 都算 this 拷贝。x0 本身在同一范围内也算。
            只认这些寄存器当 this：别的基址（从字段里取出的 MMIO 基址指针、其它对象）不动。"""
            idx = bisect.bisect_right(starts, pc) - 1
            f = starts[idx]
            if f not in this_cache:
                end = starts[idx + 1] if idx + 1 < len(starts) else f + 0x10000
                regs, a = set(), f
                while a < end and code.contains(a):
                    dd = code.dec(a)
                    if dd[0] in ("bl", "blr"):
                        break
                    if dd[0] == "movr" and dd[2] == 0:
                        regs.add(dd[1])
                    elif (dd[0] == "mem" and dd[1] and dd[2] == 0) or (dd[0] in ("movz", "movn", "movk", "movr", "addr", "addi") and dd[1] == 0) \
                            or (dd[0] == "other" and 0 in dd[1]):
                        break
                    a += 4
                this_cache[f] = (regs, f, a)
            return this_cache[f]

        def is_this(pc, rn):
            regs, f, first_end = this_regs(pc)
            if rn in regs or (rn == 0 and pc <= first_end):        # 等号：`ldr x0,[x0,#偏移]` 自己就是第一条覆盖 x0 的指令
                return True
            bs = eng.bases.get(pc) or ()                           # 类型流：基址只可能是函数的参数 0，或已知的显示对象
            return bool(bs) and all(b is not None and (b[0] == "e" and b[1][1] == 0 or b[0] in ("o", "x") and lay(b[1])[0] is fp_table) for b in bs)

        for base, raw12 in chunks_of(ctx, bundle):
            for pc in range(base, base + len(raw12) // 4 * 4, 4):
                if pc in known:
                    continue
                d = code.dec(pc)
                word = code.word(pc)
                if d[0] == "mem" and d[7] == "uimm" and d[4] not in (None, 29, 31) and lo <= d[5] < hi and d[5] + d[6] <= hi:
                    if not is_this(pc, d[4]):
                        pstat["skip_not_this"] += 1
                        continue
                    if _from_global(pc, d[4], base):
                        pstat["skip_global"] += 1
                        continue
                    nw = reencode(word, d, d[5] + delta)
                    r = Rewrite(pc, word, nw, "field", why, CONF[M], None, d[5], d[5] + delta, None, "接收者未知，范围先验")
                    if nw is None and d[0] == "mem":
                        tw = tramp_words(word, d, d[5] + delta, pick_scratch(code, pc))
                        if tw:
                            r.tramp = tw
                            out.append(r)
                            pstat["tramp"] += 1
                            continue
                    if nw is None:
                        out.failures.append(r)
                        pstat["failed"] += 1
                    else:
                        out.append(r)
                        pstat["mem"] += 1
                elif d[0] == "addi" and lo <= d[3] < hi and not d[4] and not d[5] and d[6] and d[2] != 31 and is_this(pc, d[2]) \
                        and not _from_global(pc, d[2], base):
                    nw = reencode(word, d, d[3] + delta)
                    r = Rewrite(pc, word, nw, "field", why, CONF[M], None, d[3], d[3] + delta, None, "接收者未知，范围先验")
                    (out if nw is not None else out.failures).append(r)
                    pstat["addi" if nw is not None else "failed"] += 1
                elif d[0] == "movz" and lo <= d[2] < hi:
                    # mov wN,#imm 作为寄存器偏移（[xB, xN] 不缩放，或 add xD, xB, xN）：imm 超过 ldrb/ldrh 的 4095 立即数上限才这样写
                    rn_ = d[1]
                    for ahead in range(1, 7):
                        a = pc + 4 * ahead
                        if not code.contains(a):
                            break
                        dd = code.dec(a)
                        w2 = code.word(a)
                        if (dd[0] == "mem" and dd[7] == "reg" and dd[5] == rn_ and not (w2 >> 12) & 1 and dd[4] not in (None, 29, 31) and is_this(a, dd[4])
                                and d[2] > dd[6] * 0xfff):             # 立即数放不进这个宽度的 uimm 才被迫用寄存器偏移；放得进去还用寄存器的多半是 MMIO/多处复用，不动
                            nw = (word & ~(0xffff << 5)) | ((d[2] + delta) << 5)
                            out.append(Rewrite(pc, word, nw, "field", why + "（mov 立即数作寄存器偏移）", CONF[M], None, d[2], d[2] + delta, a,
                                               "接收者未知，范围先验"))
                            pstat["movz"] += 1
                            break
                        if dd[0] == "addr" and dd[3] == rn_ and not dd[4] and not dd[5] and not (w2 >> 10) & 0x3f and dd[2] not in (29, 31) and is_this(a, dd[2]):
                            nw = (word & ~(0xffff << 5)) | ((d[2] + delta) << 5)
                            out.append(Rewrite(pc, word, nw, "field", why + "（mov 立即数作 add 偏移）", CONF[M], None, d[2], d[2] + delta, a,
                                               "接收者未知，范围先验"))
                            pstat["movz"] += 1
                            break
                        if dd[0] in ("b", "bcond", "cbz", "tbz", "ret", "br", "bl", "blr", "stop"):
                            break
                        if (dd[0] in ("movz", "movn", "movk", "movr", "addr", "addi") and dd[1] == rn_) or (dd[0] == "mem" and dd[1] and dd[2] == rn_) or (dd[0] == "other" and rn_ in dd[1]):
                            break
        fstat.update({f"prior_{k}": v for k, v in pstat.items()})

    # ---- 同一个大偏移在本 kext 别处已按字段平移，这里的 mov 却没动、又马上被当寄存器偏移用：基址类型没推出来，漏改
    moved = {r.old_off for r in out if r.kind == "field" and r.new_off != r.old_off and r.old_off >= 0x1000}
    done = {r.address for r in out}
    for cbase, cw in code.chunks:
        for k in np.nonzero((cw & 0xffe00000) == 0x52800000)[0]:
            mov, idx = cbase + 4 * int(k), int(cw[k]) & 31
            val, movk = _const_at(code, mov, idx) if idx != 31 else (None, None)
            if val not in moved or mov in done:
                continue
            for a in range((movk or mov) + 4, mov + 4 * 9, 4):
                d = code.dec(a) if code.contains(a) else ("stop",)
                if d[0] == "mem" and d[7] == "reg" and d[5] == idx and not (code.word(a) >> 12) & 1 or d[0] == "addr" and d[3] == idx and not d[4]:
                    fits = sorted(c for c, i in reg.info12.items() if i["owner"] == bundle and (reg.size12(c) or 0) > val)
                    deltas = {_region(lay(c)[0], val, 1)[0] if lay(c)[0] else 0 for c in fits}
                    extra = [x for x in _other_reads(code, movk or mov, idx, {a}) if not _same_access(code, a, x)]
                    if len(deltas) == 1 and None not in deltas and deltas != {0} and not extra:
                        delta = deltas.pop()
                        out.extend(Rewrite(at, old, new, "field", f"{bundle} 里装得下 {val:#x} 的类（{', '.join(fits[:4])}）位移一致（mov 立即数作寄存器偏移）",
                                           CONF[M], None, val, val + delta, a, "接收者未知，按类大小定")
                                   for at, old, new in _set_const(code, mov, movk, idx, val + delta) or ())
                        fstat["reg_by_size"] += 1
                    else:
                        out.failures.append(dict(address=mov, kind="field", off=val,
                                                 reason=f"{val:#x} 在本 kext 别处已平移，这里（用在 {a:#x}）没推出基址类型，查清后登记 LOAD_SEEDS；"
                                                        f"装得下的类 {fits[:6]} 位移 {deltas}，另被 {[hex(z) for z in extra]} 读"))
                    break
                if d[0] in ("b", "ret", "br", "stop", "bl", "blr"):
                    break
    # ---- B 家族类的实例大小：OSMetaClass 构造的 w3 与 new 前的 w0
    for site, cls, kind, size12, size13, mov_pc in _size_sites(ctx, bundle, eng, code):
        if cls is None:
            out.failures.append(dict(address=site, kind="size", reason=f"{kind} 的对象大小 {size12 and hex(size12)} 认不出是哪个类"))
            fstat["failed"] += 1
            continue
        rd = code.word(mov_pc) & 31
        for a, old, new in _set_const(code, mov_pc, _const_at(code, mov_pc, rd)[1], rd, size13) or [(mov_pc, code.word(mov_pc), None)]:
            r = Rewrite(a, old, new, "field", f"{cls} 实例大小（{kind}）经 {reg.layout(cls)[1]} 表：{size12:#x}→{size13:#x}",
                        "high" if kind == "OSMetaClass 构造" else "medium", cls, size12, size13, detail=f"调用点 {site:#x}")
            (out if new is not None else out.failures).append(r)
        fstat["size" if new is not None else "failed"] += 1
    out.stats = dict(vcall=dict(vstat), field=dict(fstat))
    return out, eng


def _writer(code, pc, idx, limit):
    """pc 之前（直线往回，遇到返回/跳转即止；x19–x28 由被调函数保存，可以跨调用）最近一条写寄存器 idx 的指令地址。"""
    for a in range(pc - 4, pc - 4 * (limit + 1), -4):
        d = code.dec(a) if code.contains(a) else ("stop",)
        if d[0] in ("b", "ret", "br", "stop") or (d[0] in ("bl", "blr") and not 19 <= idx <= 28):
            return None
        if d[0] in ("movz", "movn", "movk", "movr", "addr", "addi", "adrp", "adr") and d[1] == idx \
                or d[0] == "mem" and d[1] and d[2] == idx or d[0] == "other" and idx in d[1]:
            return a
    return None


def _const_at(code, mov, idx):
    """mov 处装进寄存器 idx 的常量 → (值, movk 地址或 None)；≥64 KiB 的由 `mov 低位; movk 高位,lsl #16` 两条拼成。不是 mov 立即数返回 (None, None)。"""
    val = _mov_w(code.word(mov) & 0x7fffffff, idx)
    if val is None:
        return None, None
    for a in range(mov + 4, mov + 4 * 9, 4):
        if not code.contains(a):
            break
        d = code.dec(a)
        if d[0] == "movk" and d[1] == idx:
            return (val & 0xffff | d[2] << 16, a) if d[3] == 1 else (val, None)
        if d[0] in ("b", "ret", "br", "stop", "bl", "blr", "bcond", "cbz", "tbz") or idx in _reads(code.word(a), d) or _writer(code, a + 4, idx, 1) is not None:
            break
    return val, None


def _reads(word, d):
    """粗略的源寄存器：只用来判断 mov 和 movk 之间有没有人先用了低半截。"""
    return {(word >> 5) & 31, (word >> 16) & 31} | ({d[2], d[3]} if d[0] == "mem" and not d[1] else set())


def _set_const(code, mov, movk, idx, value):
    """把 _const_at 认出的常量改成 value：[(地址, 原指令, 新指令)]；放不下返回 None。"""
    if not 0 <= value < (1 << 32 if movk else 1 << 16):
        return None
    low = code.word(mov)
    out = [(mov, low, 0x52800000 | (value & 0xffff) << 5 | idx)]
    if movk:
        high = code.word(movk)
        out.append((movk, high, high & ~(0xffff << 5) | (value >> 16) << 5))
    return out


def _ptmf2ptf(symbols):
    """OSMetaClassBase::_ptmf2ptf（第三个参数的类型各版本不同，后缀不一样）。"""
    return next((a for n, a in symbols.items() if n.startswith("__ZN15OSMetaClassBase9_ptmf2ptfEPKS_MS_FvvE")), None)


def _ptmf12(ctx):
    """旧内核里的 _ptmf2ptf。认不出就会漏改全部成员函数指针，而且哪里都不报，所以直搬时认不出直接报错。"""
    new = _ptmf2ptf(ctx.k13.symbols)
    out = {a for pairs in (load_auto(), ctx.reg.pairs) for a, b in pairs.items() if b == new} if new else set()
    if PORT.STEPS and not out:
        raise ValueError("没认出旧内核的 _ptmf2ptf，成员函数指针的虚槽没法换算")
    return out


def _same_access(code, first, again):
    """again 与 first 用同一对基址、偏移寄存器访存，中间是顺着走的、基址没改过：读出来改完写回同一个字段。"""
    x, y = code.dec(first), code.dec(again)
    if not first < again <= first + 32 or x[0] != "mem" or y[0] != "mem" or y[7] != "reg" or x[4:6] != y[4:6] or code.word(again) >> 12 & 1:
        return False
    return all(code.dec(a)[0] not in ("b", "bcond", "cbz", "tbz", "ret", "br", "bl", "blr", "stop") and x[4] not in written(code.dec(a)) for a in range(first, again, 4))


def _other_reads(code, mov, idx, uses):
    """mov 之后到 idx 被重写/函数结束前，读 idx 但不在 uses 里的指令地址（线性扫描，遇到调用即止：idx 是临时寄存器时不跨调用）。"""
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    md.detail = True
    out = []
    names = (f"w{idx}", f"x{idx}")
    a = mov + 4
    while code.contains(a) and a < mov + 0x400:
        d = code.dec(a)
        ins = next(md.disasm(struct.pack("<I", code.word(a)), a), None)
        if ins is None or d[0] in ("ret", "br", "stop", "b") or (d[0] in ("bl", "blr") and idx <= 18):
            break
        rd, wr = ins.regs_access()
        plain_write = (code.word(a) & 0x1f800000) == 0x13000000 and (code.word(a) >> 29) & 3 != 1 and code.word(a) & 31 == idx and (code.word(a) >> 5) & 31 != idx  # sbfm/ubfm：capstone 把目的寄存器也算成读
        if d[0] == "addi" and d[1] == d[2] == idx:                 # 循环步进
            a += 4
            continue
        if d[0] == "addi" and d[1] == 31 and d[5]:                 # cmp/cmn #立即数：capstone 把别名的第一个操作数当成写，漏掉过循环终点
            if d[2] == idx:
                out.append(a)
            a += 4
            continue
        if any(ins.reg_name(r) in names for r in rd) and a not in uses and not plain_write:
            out.append(a)
        if any(ins.reg_name(r) in names for r in wr):
            break
        a += 4
    return out


def _loop_end(code, mov, idx, start, delta, reads, uses, region):
    """`mov xN,#起点 … ldr [对象,xN] … add xN,xN,#步长; cmp xN,#终点`：起点终点一起移 → [(地址, 原指令, 新指令)]。
    终点放不进 cmp 时改成按序号数（mov #起点/8；ldr [对象, xN, lsl #3]；add #1；cmp #终点/8）。不是这种形状返回 None。"""
    if not isinstance(delta, int) or not all(code.dec(a)[0] == "addi" and code.dec(a)[1] == 31 and code.dec(a)[5] and code.dec(a)[4] for a in reads):
        return None
    last = max([*reads, *uses])
    steps = [a for a in range(mov + 4, last + 4, 4) if code.dec(a)[0] == "addi" and code.dec(a)[1] == code.dec(a)[2] == idx]
    if len(steps) != 1 or code.dec(steps[0])[4]:
        return None
    step, ends = code.dec(steps[0])[3], {a: code.dec(a)[3] for a in reads}
    if any(end <= start or (end - start) % step for end in ends.values()):
        return None
    if any(region(at) not in (delta, None) for at in range(start, max(ends.values()), step)):        # 一个循环走完的是同一个数组，整块一起移；有别的说法就不敢改
        return None
    compare = lambda a, end: code.word(a) & ~(0x1fff << 10) | end << 10 if 0 <= end < 0x1000 else None
    words = {a: compare(a, end + delta) for a, end in ends.items()}
    if None not in words.values():
        first = _set_const(code, mov, None, idx, start + delta)
        return first and first + [(a, code.word(a), w) for a, w in words.items()]
    if (start + delta) % step or any(code.dec(a)[0] != "mem" or code.dec(a)[7] != "reg" or code.dec(a)[6] != step or code.word(a) >> 12 & 1 for a in uses):
        return None
    first = _set_const(code, mov, None, idx, (start + delta) // step)
    edits = {a: compare(a, (end + delta) // step) for a, end in ends.items()}
    edits[steps[0]] = reencode(code.word(steps[0]), code.dec(steps[0]), 1)
    if not first or None in edits.values():
        return None
    return first + [(a, code.word(a), w) for a, w in edits.items()] + [(a, code.word(a), code.word(a) | 1 << 12) for a in sorted(set(uses))]


def _mov_w(word, rd):
    """movz/orr wRd,#imm 的值，不是返回 None。"""
    from patches.lib.epitaxy.classes.classsizes import mov_w3
    if word & 31 != rd:
        return None
    return mov_w3((word & ~31) | 3)


def new_size(reg, cls):
    """B 家族类在 13 的实例大小：子类大小不超过保留基类的取基类 13 大小，否则加自有字段区的位移。不需要改返回 None。"""
    table, via = reg.layout(cls)
    if not table or via == cls:
        return None
    s12, b12, b13 = reg.size12(cls), reg.size12(via), reg.size13(via)
    if not s12 or not b12 or not b13:
        return None
    if s12 <= b12:
        return b13
    delta, _ = _region(table, b12, 1)
    return s12 + delta if isinstance(delta, int) else None


class _Raw:
    """给 _addresses 读代码范围外的一段。"""
    def __init__(self, kernel, start, count=40):
        self.start, self.words = start, struct.unpack(f"<{count}I", kernel.read(start, 4 * count))

    def contains(self, a):
        return self.start <= a < self.start + 4 * len(self.words)

    def word(self, a):
        return self.words[(a - self.start) // 4]


def _addresses(code, start, count):
    """start 起 count 条指令里 adrp+add 取到的地址，按出现顺序。"""
    pages, out = {}, []
    for a in range(start, start + 4 * count, 4):
        if not code.contains(a):
            break
        x = code.word(a)
        if (x & 0x9f000000) == 0x90000000:
            imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
            pages[x & 31] = (a & ~0xfff) + ((imm - (1 << 21) if imm & (1 << 20) else imm) << 12)
        elif (x & 0xffc00000) == 0x91000000 and (x >> 5) & 31 in pages:
            out.append(pages[(x >> 5) & 31] + ((x >> 10) & 0xfff))
        elif (x & 0x9f000000) == 0x10000000:
            imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
            out.append(a + (imm - (1 << 21) if imm & (1 << 20) else imm))
    return out


def _size_sites(ctx, bundle, eng, code):
    """[(调用点, 类, 种类, 12 大小, 13 大小, mov 指令地址)]。"""
    from patches.lib.epitaxy.classes.family import metaclasses12
    reg = ctx.reg
    out = []
    if not hasattr(ctx, "_meta"):
        ctx._meta = metaclasses12(ctx.k12)
    for meta, m in ctx._meta.items():
        cls = m["name"]
        if not code.contains(m["site"]) or reg.info12.get(cls, {}).get("owner") != bundle:
            continue
        n = new_size(reg, cls)
        if n is None or n == m["size"]:
            continue
        for back in range(1, 15):
            a = m["site"] - 4 * back
            if code.contains(a) and _const_at(code, a, 3)[0] == m["size"]:
                out.append((m["site"], cls, "OSMetaClass 构造", m["size"], n, a))
                break
    # OSObject::operator new(大小) 与 operator delete(指针, 大小)：逐个调用点认，认不出就当失败（分配小了会越界写坏内核堆）
    from patches.lib.epitaxy.classes.maps import load_auto
    # {新内核地址: (是不是 new, 大小在哪个寄存器)}；15 起是带类型的 OSObject_typed_operator_new(视图, 大小) / delete(视图, 指针, 大小)
    names = {ctx.k13.symbols.get(n): what for n, what in (("__ZN8OSObjectnwEm", (True, 0)), ("__ZN8OSObjectdlEPvm", (False, 1)),
                                                          ("_OSObject_typed_operator_new", (True, 1)), ("_OSObject_typed_operator_delete", (False, 2)))}
    calls = {a: names[b] for a, b in reg.pairs.items() if b in names}
    metas = {meta: m["name"] for meta, m in ctx._meta.items()}
    for cbase, cw in code.chunks:
        for k in np.nonzero(((cw & 0x7c000000) == 0x14000000))[0]:
            pc = cbase + 4 * int(k)
            imm = int(cw[k]) & 0x3ffffff
            found = calls.get(pc + 4 * (imm - (1 << 26) if imm & 0x2000000 else imm))
            if found is None:
                continue
            new, size_reg = found
            mov = next((a for a in range(pc - 4, pc - 4 * 8, -4)
                        if code.contains(a) and _mov_w(code.word(a), size_reg) is not None), None)
            if mov is None:
                last = _writer(code, pc, size_reg, 6)
                if last is None or code.dec(last)[0] != "movr":           # `mov 大小, 参数; b new`：类自己的 operator new/delete，大小是调用者给的
                    out.append((pc, None, "new" if new else "delete", None, None, pc))
                continue
            size = _const_at(code, mov, size_reg)[0]
            hits = {n for n, i in reg.info12.items() if i["size"] == size}
            if new:                                                      # 紧接着的构造里会取该类的元类对象地址
                near = _addresses(code, pc + 4, 40)
                call = next((d[-1] for d in (code.dec(a) for a in range(pc + 4, pc + 60, 4) if code.contains(a)) if d[0] == "bl"), None)
                if isinstance(call, int):                                  # 构造函数没内联：看它写的元类/虚表（可能在别的 kext 里）
                    near += _addresses(code if code.contains(call) else _Raw(ctx.k12.kernel, call), call, 40)
                found = [n for n in (metas.get(a) or reg.vt_name12.get(a) for a in near) if n in hits]
            else:                                                        # 只在类虚表槽 1（析构并释放）里调用
                f = max((v[1][1] for v in (reg.vt12(n) for n in hits) if v and v[1][1] <= pc), default=None)
                found = [n for n in hits if reg.vt12(n) and reg.vt12(n)[1][1] == f and pc - f < 0x200]
            cls = found[0] if found else None
            if cls is None:
                own = [n for n in hits if reg.info12[n].get("owner") == bundle]
                if not new or all((new_size(reg, n) or size) == size for n in own):      # 本 kext 里这个大小的类都不变；delete 的大小 13 只拿来统计
                    continue
                out.append((pc, None, "new", size, None, pc))
                continue
            n = reg.size13(cls) if not reg.ported(cls) and reg.size13(cls) else new_size(reg, cls)
            if n is not None and n != size:
                out.append((pc, cls, "new" if new else "delete", size, n, mov))
    return out


def apply(plan_, code, base):
    """把计划里需要改的指令字写进 12 代码字节（返回新 bytes 与改了的条数）。只改 changed 且编码成功的项。"""
    buf = bytearray(code)
    n = 0
    for r in plan_:
        if r.new is None or r.new == r.old:
            continue
        off = r.address - base
        if struct.unpack_from("<I", buf, off)[0] != r.old:
            raise ValueError(f"{r.address:#x} 的原指令不是 {r.old:#010x}")
        struct.pack_into("<I", buf, off, r.new)
        n += 1
    return bytes(buf), n


@lru_cache(maxsize=1)
def _default_ctx():
    return Context()
