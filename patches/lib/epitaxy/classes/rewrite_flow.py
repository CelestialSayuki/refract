"""rewrite 的数据流引擎：kext 内按函数做前向抽象解释，推每个寄存器/栈槽装的是什么（对象类、虚表、槽函数、常量、栈地址）。

抽象值（元组，None = 不知道）：
  ("o", 类, 把握)               指向某类对象的指针
  ("v", 类或None, 把握, 位移)     对象的虚表指针（`ldr x,[obj]`；类 None = 对象类型不明）
  ("f", 类或None, 槽偏移, 把握, ldr 地址)   从虚表取出的槽函数
  ("i", 类, 成员偏移, 把握)       this + 立即数（成员地址）
  ("x", 类, 把握)                this + 寄存器（成员数组，后续立即数仍是字段偏移）
  ("y", 类, 偏移, 把握)          this + 偏移 + 寄存器（内嵌成员里的数组元素）
  ("c", 值) 常量/地址   ("s", 位移) 栈地址（相对入口 sp）   ("p", ldr 地址, 基址种类) 从内存读出的其它指针
  ("n", 调用地址)                调用返回的未知指针（只用来认"同一个对象"：new 之后构造、写虚表时把副本一起换成该类）
  ("a", ldr 地址)                从类型不明的指针偏移 0 读出（可能是虚表，也可能是指针的指针；再按非 0 偏移读出、被 blr 的才算虚调用）
合流：同值保留；两个对象/虚表取最近公共基类（推不出就 None）；其它不同即 None。
函数入口状态 = 所有已知入边的合流：虚表槽种子（x0 = 类，x1.. = 13 符号名解出的参数类型）、kext 内 bl/b 调用点的实参、
已知注册函数的回调（定时器/中断/commandGate/runAction/thread_call/通知）；地址被别处拿走的函数、别的 kext 调进来的函数加一条"全未知"入边。
函数间只传参数类型、返回类型、字段类型表（store 收集，key = (字段所属类, 偏移)）、全局变量类型表，迭代到不变（最多 ROUNDS 轮）。
"""
import bisect
import struct
from collections import defaultdict

import numpy as np

from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.rewrite_classes import H, L, M
from patches.lib.epitaxy.classes.classsizes import mov_w3
from patches.lib.epitaxy.classes.rewrite_isa import decode
from patches.lib.parallel import CORES, fork_map, spare

PORT = port.current()

ROUNDS = 5
VARIANTS = 4
BLOCK_VISITS = 24
ARGS = 8
NONE8 = (None,) * ARGS
class _Bottom(str):
    """还没有任何来源的值。只有一个，用 is 比；在进程间传来传去也还是这一个。"""
    __slots__ = ()

    def __reduce__(self):
        return "BOT"


BOT = _Bottom("bot")
IDENT = ("n", "p", "a", "e")                       # 有身份的未知值（按产生它的指令地址区分），相等即同一个对象


HEAP = "plain@heap:"                               # 固定大小的匿名堆结构（IOMalloc/new，不写虚表）：每个分配点当一个私有类，只为跟踪存在它字段里的对象指针
ALLOCATORS = {"_IOMalloc", "_IOMallocZero", "__Znwm", "__Znam", "_kern_os_malloc"}


def is_heap(v):
    return isinstance(v, tuple) and v[0] == "o" and v[1].startswith(HEAP)


def ident(v):
    return v is not None and v is not BOT and v[0] in IDENT and v[1] is not None


def field_address(v, off):
    """类型不明的对象里某个字段的地址：("q", 对象, 偏移)。经栈转手后再取值，仍认得出和直接取的是同一个字段。"""
    base, at = (v[1], v[2]) if v[0] == "q" else (v, 0)
    return ("q", base, at + off) if at + off else base


# 13 符号的限定名 → 返回对象类（静态工厂、非虚 getter）
FACTORY = {
    "IOWorkLoop::workLoop": "IOWorkLoop", "IOCommandGate::commandGate": "IOCommandGate",
    "IOInterruptEventSource::interruptEventSource": "IOInterruptEventSource",
    "IOFilterInterruptEventSource::filterInterruptEventSource": "IOFilterInterruptEventSource",
    "IOTimerEventSource::timerEventSource": "IOTimerEventSource",
    "IOBufferMemoryDescriptor::inTaskWithOptions": "IOBufferMemoryDescriptor",
    "IOBufferMemoryDescriptor::inTaskWithPhysicalMask": "IOBufferMemoryDescriptor",
    "IOMemoryDescriptor::map": "IOMemoryMap", "IOMemoryDescriptor::createMappingInTask": "IOMemoryMap",
    "IOService::serviceMatching": "OSDictionary", "IOService::nameMatching": "OSDictionary",
    "IOService::resourceMatching": "OSDictionary", "IOService::propertyMatching": "OSDictionary",
    "IOService::registryEntryIDMatching": "OSDictionary", "IOService::addLocation": "OSDictionary",
    "IOService::waitForMatchingService": "IOService", "IOService::waitForService": "IOService",
    "IOService::copyMatchingService": "IOService", "IOService::getMatchingServices": "OSIterator",
    "IOService::getServiceRoot": "IOService", "IOService::getResourceService": "IOService",
    "IOService::getPMRootDomain": "IOPMrootDomain", "IOService::getPlatform": "IOPlatformExpert",
    "IOService::addMatchingNotification": "IONotifier", "IOService::addNotification": "IONotifier",
    "IOService::mapDeviceMemoryWithIndex": "IOMemoryMap", "IOService::getDeviceMemoryWithIndex": "IODeviceMemory",
    "IOService::copyClientWithCategory": "IOService", "IOService::getProvider": "IOService",
    "IOService::getWorkLoop": "IOWorkLoop", "IORegistryEntry::fromPath": "IORegistryEntry",
    "IORegistryEntry::getRegistryRoot": "IORegistryEntry", "IORegistryIterator::iterateOver": "IORegistryIterator",
    "IORegistryEntry::getProperty": "OSObject", "IORegistryEntry::copyProperty": "OSObject",
    "IORegistryEntry::getParentEntry": "IORegistryEntry", "IORegistryEntry::copyParentEntry": "IORegistryEntry",
    "IORegistryEntry::getChildEntry": "IORegistryEntry", "IORegistryEntry::copyChildEntry": "IORegistryEntry",
    "IOMemoryMap::getMemoryDescriptor": "IOMemoryDescriptor", "OSMetaClass::allocClassWithName": "OSObject",
    "IODMACommand::withSpecification": "IODMACommand", "IODMACommand::withRefCon": "IODMACommand",
    "OSCollectionIterator::withCollection": "OSCollectionIterator", "IOReporter::createLegend": "OSDictionary",
}
# 虚函数（按方法名）→ 返回对象类
VGETTER = {
    "getWorkLoop": "IOWorkLoop", "getProvider": "IOService", "getProperty": "OSObject", "copyProperty": "OSObject",
    "getParentEntry": "IORegistryEntry", "getChildEntry": "IORegistryEntry", "copyParentEntry": "IORegistryEntry",
    "copyChildEntry": "IORegistryEntry", "getChildIterator": "OSIterator", "getParentIterator": "OSIterator",
    "getClient": "IOService", "getClientIterator": "OSIterator", "getProviderIterator": "OSIterator",
    "getOpenClientIterator": "OSIterator", "getOpenProviderIterator": "OSIterator", "getNextObject": "OSObject",
    "getObject": "OSObject", "getLastObject": "OSObject", "getAnyObject": "OSObject", "getFirstObject": "OSObject",
    "copyClientWithCategory": "IOService", "getMemoryDescriptor": "IOMemoryDescriptor", "makeMapping": "IOMemoryMap",
    "dictionaryWithProperties": "OSDictionary",
}
# 注册回调：限定名/虚方法名 → [(回调参数下标, 回调的实参来源)]；来源是参数下标或类名（固定类型）
CALLBACKS = {
    "IOTimerEventSource::timerEventSource": [(1, (0,))],
    "IOInterruptEventSource::interruptEventSource": [(1, (0,))],
    "IOFilterInterruptEventSource::filterInterruptEventSource": [(1, (0,)), (2, (0,))],
    "IOCommandGate::commandGate": [(1, (0,))],
    "thread_call_allocate": [(0, (1,))], "thread_call_allocate_with_priority": [(0, (1,))],
    "thread_call_allocate_with_options": [(0, (1,))],
    "IOService::addMatchingNotification": [(2, (3, 4, "IOService"))],
    "@runAction": [(1, (2, 3, 4, 5, 6))],                      # IOWorkLoop::runAction(action, target, a0..a3)
    "@registerInterest": [(2, (3, 4, None, "IOService"))],
    "@registerInterrupt": [(3, (2, 4, "IOService"))],
}


# ---------------------------------------------------------------- Itanium 名字的最小解析

def _source_name(s, i):
    j = i
    while j < len(s) and s[j].isdigit():
        j += 1
    if j == i:
        return None, i
    n = int(s[i:j])
    return s[j:j + n], j + n


def qualname(sym):
    """__ZN9IOService5startEPS_ → ("IOService", "start", 参数串, 是否构造/析构)。不是成员函数返回 None。"""
    if not sym or not sym.startswith("__Z"):
        return None
    s = sym[3:]
    if s.startswith("N"):
        i = 1
        while i < len(s) and s[i] in "KVr":
            i += 1
        parts = []
        while i < len(s) and s[i] != "E":
            if s[i] in "CD" and i + 1 < len(s) and s[i + 1] in "0123":
                parts.append(("ctor" if s[i] == "C" else "dtor"))
                i += 2
                continue
            name, j = _source_name(s, i)
            if name is None:
                return None
            parts.append(name)
            i = j
        if len(parts) < 2:
            return None
        return parts[-2], parts[-1], s[i + 1:], parts[-1] in ("ctor", "dtor"), parts[:-1]
    name, j = _source_name(s, 0)
    if name is None:
        return None
    return None, name, s[j:], False, []


_BUILTIN_GPR = set("bcahstijlmxyw")
_BUILTIN_FP = set("fde")


def param_types(sym):
    """成员函数参数的寄存器类型：[(寄存器 x1.., 类名或 None)]。只认指针/引用到类、整数、浮点；遇到看不懂的停止。"""
    q = qualname(sym)
    if not q or q[3]:
        return []
    prefixes = q[4]
    subs = []
    acc = []
    for p in prefixes:                                      # 嵌套名的每个前缀是一个替换候选
        acc.append(p)
        subs.append(("class", p))
    s = q[2]
    out, reg, i = [], 1, 0

    def parse(i):
        """返回 (类型描述, 新位置)；类型描述 ("ptr", 类名或None) / ("int",) / ("fp",) / ("class", 名)"""
        if i >= len(s):
            return None, i
        c = s[i]
        if c in "KVr":
            t, j = parse(i + 1)
            if t and t[0] != "int" and t[0] != "fp":
                subs.append(t)
            return t, j
        if c in "PR":
            t, j = parse(i + 1)
            if t is None:
                return None, j
            r = ("ptr", t[1] if t[0] == "class" else None)
            subs.append(r)
            return r, j
        if c in _BUILTIN_GPR or c == "v":
            return ("int",), i + 1
        if c in _BUILTIN_FP:
            return ("fp",), i + 1
        if c.isdigit():
            name, j = _source_name(s, i)
            t = ("class", name)
            subs.append(t)
            return t, j
        if c == "S":
            j = s.find("_", i)
            if j < 0:
                return None, i
            code = s[i + 1:j]
            k = 0 if code == "" else (int(code, 36) + 1 if code.isalnum() else None)
            if k is None or k >= len(subs):
                return None, j + 1
            return subs[k], j + 1
        if c == "F":                                         # 函数类型：F 返回 参数… E
            depth, j = 1, i + 1
            while j < len(s) and depth:
                if s[j] == "F":
                    depth += 1
                elif s[j] == "E":
                    depth -= 1
                j += 1
            t = ("fn",)
            subs.append(t)
            return t, j
        return None, i

    if s == "v":
        return []
    while i < len(s) and reg < ARGS:
        t, j = parse(i)
        if t is None or j == i:
            break
        i = j
        if t[0] == "fp":
            continue
        if t[0] == "class":                                  # 按值传结构体：寄存器个数不定，停
            break
        out.append((reg, t[1] if t[0] == "ptr" else None))
        reg += 1
    return out


# ---------------------------------------------------------------- 合流

class Lattice:
    def __init__(self, reg):
        self.reg = reg
        self._lca = {}

    def lca(self, a, b):
        if a == b:
            return a
        if self.reg is None or a is None or b is None:
            return None
        key = (a, b) if a < b else (b, a)
        if key not in self._lca:
            self._lca[key] = self.reg.lca(a, b)
        return self._lca[key]

    def join(self, a, b):
        if a is BOT:
            return b
        if b is BOT or a == b:
            return a
        if a is None or b is None or a[0] != b[0]:
            return None
        k = a[0]
        if k == "o":
            c = self.lca(a[1], b[1])
            return ("o", c, min(a[2], b[2])) if c else None
        if k == "v":
            if a[3] != b[3]:
                return None
            c = self.lca(a[1], b[1])
            return ("v", c, min(a[2], b[2]) if c else L, a[3])
        if k == "f":
            if a[2] != b[2]:
                return None
            c = self.lca(a[1], b[1])
            return ("f", c, a[2], min(a[3], b[3]) if c else L, a[4] if a[4] == b[4] else None)
        if k == "i":
            if a[2] != b[2]:
                return None
            c = self.lca(a[1], b[1])
            return ("i", c, a[2], min(a[3], b[3])) if c else None
        if k == "y":
            return ("y", a[1], a[2], min(a[3], b[3])) if a[1:3] == b[1:3] else None
        if k == "x":
            return ("x", a[1], min(a[2], b[2])) if a[1] == b[1] else None
        if k == "p":
            return ("p", None, "unk" if "unk" in (a[2], b[2]) else a[2])
        if k == "a":
            return ("a", None, a[2] if a[2] == b[2] else "merge")
        if k in ("n", "e"):
            return None
        return None

    def join_regs(self, a, b):
        if a is b or a == b:
            return a
        join = self.join
        return tuple([x if x is y else join(x, y) for x, y in zip(a, b)])

    def join_state(self, a, b):
        if a == b:                                              # 循环里绝大多数是同一个状态再来一遍
            return a
        regs = self.join_regs(a[0], b[0])
        stack = {k: v for k, v in ((k, self.join(a[1][k], b[1][k])) for k in a[1].keys() & b[1].keys()) if v is not None}
        return regs, stack


def cap(v, conf):
    """把值的把握压到 conf 以下（经调用点传参、字段表、返回值得来的类型最多 medium）。"""
    if v is None or v is BOT:
        return v
    if v[0] == "o":
        return ("o", v[1], min(v[2], conf))
    if v[0] == "v":
        return ("v", v[1], min(v[2], conf), v[3])
    if v[0] == "i":
        return ("i", v[1], v[2], min(v[3], conf))
    if v[0] == "y":
        return ("y", v[1], v[2], min(v[3], conf))
    if v[0] == "x":
        return ("x", v[1], min(v[2], conf))
    return v


# ---------------------------------------------------------------- 引擎

class Code:
    def __init__(self, chunks):
        self.chunks = [(b, np.frombuffer(r[:len(r) // 4 * 4], dtype="<u4")) for b, r in chunks]
        self._spans = [(b, b + 4 * len(w), w.tolist()) for b, w in self.chunks]
        self._dec = {}
        self.noreturn = set()                  # 不返回的外部函数（___stack_chk_fail；12 的 _panic 没标 noreturn，后面照常有代码，不算）：bl 它们之后不是顺序执行，而常常是下一个函数的开头

    def word(self, a):
        for lo, hi, w in self._spans:
            if lo <= a < hi:
                return w[(a - lo) // 4]
        return None

    def contains(self, a):
        for lo, hi, _ in self._spans:
            if lo <= a < hi:
                return True
        return False

    def dec(self, a):
        d = self._dec.get(a)
        if d is None:
            x = self.word(a)
            d = decode(x, a) if x is not None else ("stop",)
            if d[0] == "bl" and d[1] in self.noreturn:
                d = ("stop",)
            self._dec[a] = d
        return d


AHEAD = 200                                                    # 少于这么多个函数要算，就不值得分出去
LISTS = ("slot_sites", "field_sites", "field_spans")           # 最后一轮的记录：地址 → 列表 / 集合 / 单个值
SETS = ("bases", "reg_uses", "reg_sites", "ptmf_this")
DICTS = ("calls", "unknown_src")


class Memo:
    """同一个 kext 反复分析时（各轮迭代、infer 的各轮、最后出改写方案）重复用的东西。入口集合一样才能沿用：控制流和跳转表都由它定。

    一个函数的分析只取决于入口状态和它读到的共享信息（返回类型、字段类型、成员、分配点……）。读过什么、读到的值、写了什么都记下来；
    下次入口状态和读到的值都没变，就把写过的照原样再写一遍，不用重跑。"""

    def __init__(self):
        self.base, self.explored, self.tables, self.dec, self.runs = None, {}, {}, {}, {}

    def bind(self, eng):
        if self.base != eng.entries:
            self.__init__()
            self.base = set(eng.entries)
        eng.memo, eng._explored, eng.tables, eng.code._dec = self, self.explored, self.tables, self.dec


class Engine:
    """一个 kext 的分析。reg=None 时不推类型（只认"从某对象虚表取槽"的形状，给 13 侧回归用）。

    hooks（可选）：ext_name(12 目标) → 13 符号；const_load(地址) → 值；vtable_class(虚表 slot0 地址) → 类名；
    meta_class(元类对象) → 类名；data_segment(地址) → 是否可写全局区。"""

    def __init__(self, code, reg=None, hooks=None):
        self.code = code
        self.reg = reg
        self.lat = Lattice(reg)
        self.h = hooks or {}
        self.entries = set()
        self.ptmf = set()                      # _ptmf2ptf 的地址
        self.ptmf_this = defaultdict(set)      # 调它的 bl 地址 → 参数 0（虚槽按这个对象的虚表算）
        self.ctors = set()                     # 构造函数：在自己的参数 0 上写虚表（或转调这样的函数）
        self.load_pins, self.ret_pins = {}, {}  # ldr / 调用地址 → 类（字段集合定出的，见 infer.py；类型流自己推得出时不用）
        self.pinned_ret = {}                   # 函数 → 返回值类（签名串里的 `T *` 返回类型）
        self.pinned = {}                       # 函数 → {参数下标: 类型}：人工核实的参数类型，不被"同槽有接收者不明的虚调用"之类的放宽冲掉
        self.seeds = defaultdict(list)         # 函数 → [参数元组]
        self.unknown_in = set()                # 有"全未知"入边的函数
        self.edges = {}                        # 本轮收集：函数 → 合流后的参数元组
        self.prev_edges = {}
        self.rets, self.prev_rets = {}, {}
        self.fields, self.prev_fields = {}, {}
        self.tables = {}                       # br 地址 → 跳转目标
        self.same_field = defaultdict(set)     # ("q", 未知对象, 偏移) → 别处定出的类型
        self.globals_, self.prev_globals = {}, {}
        self.escaped, self.registered, self.addr_taken = set(), set(), set()
        self.newslot = {}                      # 本 kext 新增槽的实现函数 → {槽偏移}（参数只来自 kext 内的虚调用）
        self.vimpls = {}                       # (类, 槽偏移) → 本 kext 里可能被派发到的实现函数
        self.unknown_voffs, self.prev_unknown_voffs = set(), set()
        self.allocs = defaultdict(set)         # 分配调用（operator new）地址 → 构造出的类
        self.members = defaultdict(set)        # (外层类, 偏移) → 在这个位置写过虚表的类：嵌在外层对象里的成员对象
        self.unknown_src = {}                  # 接收者不明的取槽 ldr → 对象指针的来源（argN/ret/field/deref/load/none/merge）
        self.nsrc = {}                         # 调用地址 → 返回类型不明的调用是谁（诊断：补 FACTORY/VGETTER 用）
        self.recording = False                 # 最后一轮：各函数记下的合到一起
        self.slot_sites = defaultdict(list)    # ldr 地址 → [(类, 槽偏移, 把握)]
        self.calls = {}                        # ldr 地址 → blr/br 地址
        self.indirect = []                     # (blr 地址, 取指针的 ldr 地址或 None, 基址种类)
        self.field_sites = defaultdict(list)   # 指令地址 → [(类, 12 偏移(指令立即数), 访问宽度/种类, 基址值种类, 把握)]
        self.field_spans = defaultdict(list)   # 经成员指针的访问：地址 → [(类, 成员偏移, 有效偏移)]
        self.reg_uses = defaultdict(set)       # 同上，不论 xN 是不是常量：地址 → {(类, 寄存器, 把握)}
        self.reg_sites = defaultdict(set)      # 寄存器偏移访问 [对象, xN] / add xD,对象,xN 且 xN 是常量：地址 → {(类, 常量, 常量寄存器, 把握)}
        self.bases = defaultdict(set)          # 指令地址 → 基址寄存器的抽象值（诊断与范围先验用）
        self.regions = {}                      # 函数 → 访问过的指令地址集合（最后一轮）
        self.memo, self.reads, self.log = Memo(), {}, []
        self._explored = {}                    # 控制流只由代码和入口集合决定，各轮重复用：函数 → (入口数, 块首, 指令, 直线段)

    # ---- 准备
    def add_entry(self, f, args=None, unknown=False):
        if not self.code.contains(f):
            return
        self.entries.add(f)
        if args is not None:
            self.seeds[f].append(args)
        if unknown:
            self.unknown_in.add(f)

    def entry_state(self, f):
        acc = BOT
        for a in self.seeds.get(f, ()):
            acc = a if acc is BOT else self.lat.join_regs(acc, a)
        e = self.prev_edges.get(f)
        if e is not None:
            acc = e if acc is BOT else self.lat.join_regs(acc, e)
        if f in self.newslot and self.newslot[f] & self.prev_unknown_voffs and acc is not BOT:
            acc = (acc[0],) + (None,) * (ARGS - 1)             # 有接收者不明的同槽虚调用：参数不能只看已知调用点
        if (f in self.unknown_in or f in self.escaped or acc is BOT or
                (f in self.addr_taken and f not in self.registered)):
            this = BOT                                         # 虚表槽函数：参数可以被未知调用点污染，但 this 永远是该虚表所属类（或其子类）的实例
            for a in self.seeds.get(f, ()):
                if isinstance(a[0], tuple) and a[0][0] == "o":
                    this = a[0] if this is BOT else self.lat.join(this, a[0])      # 几个类共用的函数：取共同祖先，不能当成未知（字段会原样漏改）
            if this is BOT and f not in self.unknown_in and e is not None and isinstance(e[0], tuple) and e[0][0] == "o":
                this = e[0]                                    # 函数指针被传出去（escaped）但直接调用者一致地传同一类：沿用，比把 this 当未知（字段偏移不改、槽按先验移）强
            acc = NONE8 if this is BOT or this is None else (this,) + NONE8[1:]
        for r, v in self.pinned.get(f, {}).items():
            acc = acc[:r] + (v,) + acc[r + 1:]
        regs = [("e", (f, r)) if a is BOT or a is None else a for r, a in enumerate(acc)] + [None] * (31 - ARGS) + [("s", 0)]
        return tuple(regs), {}

    # ---- CFG
    def jump_table(self, a):
        """a 处 br 的跳转目标；不是跳转表返回 None。"""
        if a not in self.tables:
            self.tables[a] = self.near_table(a) or self.loose_table(a, (self.code.word(a) >> 5) & 31) or self.packed_table(a)
        return self.tables[a]

    def near_table(self, a):
        """br xB 前面是 `adr xT,表; (cmp wI,#N; b.hi)…; ldrsw xB,[xT,xI,lsl#2]; add xB,xB,xT` 的典型 switch：返回表里 N+1 个目标；认不出返回 None。
        没有 cmp 上界的不猜（返回 None）。"""
        code = self.code
        if not code.contains(a):
            return None
        w = code.word(a)
        if (w & 0xfffffc1f) != 0xd61f0000:
            return None
        B = (w >> 5) & 31
        # 往前找 add xB,xB,xT 与 ldrsw xB,[xT,...]
        T = None
        for back in range(1, 6):
            x = code.word(a - 4 * back) if code.contains(a - 4 * back) else 0
            if (x & 0xffe0fc00) == 0x8b000000 and (x & 31) == B:
                rn, rm = (x >> 5) & 31, (x >> 16) & 31
                T = rm if rn == B else rn if rm == B else None
                break
        if T is None:
            return None
        base = None
        for back in range(1, 12):
            pc = a - 4 * back
            if not code.contains(pc):
                break
            d = code.dec(pc)
            if d[0] == "adr" and d[1] == T:
                base = d[2]
                bound = None
                for b2 in range(1, 24):                                  # adr 之前（或之后几条）找 cmp wI,#N 紧跟 b.hi/b.hs
                    q = pc + 4 * (6 - b2)
                    if not code.contains(q) or not code.contains(q + 4):
                        continue
                    wq, wn = code.word(q), code.word(q + 4)
                    if (wq & 0xff80001f) == 0x7100001f and (wn & 0xff000010) == 0x54000000 and (wn & 0xf) in (8, 2):
                        bound = ((wq >> 10) & 0xfff) + 1
                        break
                if bound is None or bound > 512:
                    return None
                out = []
                for i in range(bound):
                    t = base + struct.unpack("<i", struct.pack("<I", code.word(base + 4 * i) if code.contains(base + 4 * i) else 0))[0] \
                        if code.contains(base + 4 * i) else None
                    if t is None or not code.contains(t):
                        return None
                    out.append(t)
                return out
        return self.far_table(a, B)

    def far_table(self, a, B):
        """循环里的 switch：`adr xT,表` 被提到循环外（离 br 很远），上界 cmp wI,#N; b.hi 仍紧挨着 ldrsw xB',[xT,xI,lsl#2]。
        也处理 `add xB,xI2,xB`（表基址与结果同一个寄存器）。索引寄存器要与 cmp 的对上，adr 与 ldrsw 之间不能再有写 xT 的指令；对不上就返回 None。"""
        code = self.code
        index = pair = T = None
        for back in range(1, 8):
            x = code.word(a - 4 * back) if code.contains(a - 4 * back) else 0
            if pair is None and (x & 0xffe0fc00) == 0x8b000000 and (x & 31) == B:        # add xB,x,x
                pair = {(x >> 5) & 31, (x >> 16) & 31}
            elif pair and (x & 0xffe0fc00) == 0xb8a07800 and {x & 31, (x >> 5) & 31} == pair:   # ldrsw x?,[xT,xI,lsl#2]
                index, at, T = (x >> 16) & 31, a - 4 * back, (x >> 5) & 31
                break
        if index is None:
            return None
        bound = None
        for back in range(1, 10):
            q = at - 4 * back
            if not code.contains(q):
                break
            wq, wn = code.word(q), code.word(q + 4)
            dq = code.dec(q)
            if dq[0] == "movr" and dq[1] == index:                                       # b.hi 之后的 mov wI,wX：cmp 比的是 wX
                index = dq[2]
                continue
            if (wq & 0x7f80001f) == 0x7100001f and (wq >> 5) & 31 == index and (wn & 0xff000010) == 0x54000000 and (wn & 0xf) in (8, 2):
                bound = ((wq >> 10) & 0xfff) + (1 if (wn & 0xf) == 8 else 0)
                break
        if not bound or bound > 512:
            return None
        base = None
        for back in range(1, 4096):
            q = at - 4 * back
            if not code.contains(q):
                return None
            d = code.dec(q)
            if d[0] == "adr" and d[1] == T:
                base = d[2]
                break
            if (d[0] in ("movz", "movn", "movk", "movr", "addr", "addi") and d[1] == T) or (d[0] == "other" and T in d[1]) \
                    or (d[0] == "mem" and d[1] and T in (d[2], d[3])):
                return None
        if base is None:
            return None
        out = []
        for i in range(bound):
            if not code.contains(base + 4 * i):
                return None
            t = base + struct.unpack("<i", struct.pack("<I", code.word(base + 4 * i)))[0]
            if not code.contains(t):
                return None
            out.append(t)
        return out

    def loose_table(self, a, B):
        """前两种写法都对不上时（ldrsw/add/br 之间夹着别的指令、上界比较离得远）：表长从表内容定，读到目标出函数或撞上另一张表为止。
        认不出跳转表的代价很大：分支里的代码全按"什么都不知道"分析，字段访问静默漏改。"""
        code = self.code
        word = lambda pc: code.word(pc) if code.contains(pc) else 0
        want, T, at = {B}, None, None
        for back in range(1, 16):
            pc = a - 4 * back
            x = word(pc)
            rd = x & 31
            if (x & 0xffe0fc00) == 0x8b000000 and rd in want and want != {B, None} and T is None:      # add xB,x,x
                want = {(x >> 5) & 31, (x >> 16) & 31}
            elif (x & 0xffe0fc00) == 0xb8a07800 and rd in want and len(want) == 2:                     # ldrsw xD,[xT,xI,lsl#2]
                T, at = (x >> 5) & 31, pc
                break
        if T is None:
            return None
        base = None
        for back in range(1, 4096):
            pc = at - 4 * back
            if not code.contains(pc):
                return None
            d = code.dec(pc)
            if d[0] == "adr" and d[1] == T:
                base = d[2]
                break
            if pc in self.entries:
                return None
        if base is None:
            return None
        i = bisect.bisect_right(self.sorted_entries, a)
        lo, hi = self.sorted_entries[i - 1], self.sorted_entries[i] if i < len(self.sorted_entries) else 1 << 64
        tables = {d[2] for pc in range(lo, min(hi, base), 4) if code.contains(pc) for d in (code.dec(pc),) if d[0] == "adr" and d[2] > base}
        out, pc = [], base
        while len(out) < 512 and code.contains(pc) and pc not in tables:
            t = base + struct.unpack("<i", struct.pack("<I", word(pc)))[0]
            if t & 3 or not lo <= t < base:
                break
            out.append(t)
            pc += 4
        return out or None

    def packed_table(self, a):
        """新编译器的写法：表在只读数据里，每项 1 或 2 字节：`cmp wI,#N; b.hi; …; adrp+add xT,表; adr xB,起点; ldrb/ldrh wJ,[xT,xI]; add xB,xB,xJ,lsl#2; br xB`。"""
        code, B = self.code, self.code.word(a) >> 5 & 31
        word = lambda pc: code.word(pc) if code.contains(pc) else 0
        x = word(a - 4)
        if x & 0xffe0ffff != 0x8b000800 | B << 5 | B:
            return None
        J, base, table, index, size, bound = x >> 16 & 31, None, None, None, 0, None
        for pc in range(a - 8, a - 80, -4):
            x, d = word(pc), code.dec(pc) if code.contains(pc) else ("stop",)
            if d[0] == "adr" and d[1] == B and base is None:
                base = d[2]
            elif index is None and x & 0xffe0ec1f in (0x38606800 | J, 0x78606800 | J):
                T, index, size = x >> 5 & 31, x >> 16 & 31, 1 if x >> 30 == 0 else 2
            elif index is not None and table is None and d[0] == "adrp" and x & 31 == T:
                table = isa.address_target(x, word(pc + 4), pc)
            elif index is not None and x & 0x7f80001f == 0x7100001f and x >> 5 & 31 == index and word(pc + 4) & 0xff00001f == 0x54000008:
                bound = (x >> 10 & 0xfff) + 1
                break
            elif index is not None and d[0] == "movr" and d[1] == index:
                index = d[2]
        if None in (base, table, bound):
            return None
        raw = self.h["read"](table, bound * size) if "read" in self.h else b""
        out = [base + 4 * int.from_bytes(raw[i:i + size], "little") for i in range(0, len(raw), size)]
        return out if out and all(map(code.contains, out)) else None

    @property
    def sorted_entries(self):
        if getattr(self, "_sorted", None) is None or self._sorted[0] != len(self.entries):
            self._sorted = len(self.entries), sorted(self.entries)
        return self._sorted[1]

    def explore(self, f):
        """从 f 出发可达的指令与块首。b/条件分支到别的函数入口 = 尾调用，不跟。"""
        key = f, len(self.entries)                                       # 入口只增不减，个数没变就是没变
        known = self._explored.get(key)
        if known is None:
            known = self._explored[key] = (*self._explore(f), {})
        return known

    def _explore(self, f):
        leaders, seen, stack = {f}, set(), [f]
        code = self.code
        while stack:
            a = stack.pop()
            while True:
                if a in seen or not code.contains(a):
                    break
                seen.add(a)
                d = code.dec(a)
                k = d[0]
                if k in ("b", "bcond", "cbz", "tbz"):
                    t = d[-1]
                    if code.contains(t) and not (t in self.entries and t != f):
                        leaders.add(t)
                        stack.append(t)
                    if k == "b":
                        break
                    leaders.add(a + 4)
                    stack.append(a + 4)
                    break
                if k == "br":
                    jt = self.jump_table(a)
                    for t in jt or ():
                        if t not in self.entries or t == f:
                            leaders.add(t)
                            stack.append(t)
                    break
                if k in ("ret", "stop"):
                    break
                a += 4
                if a in self.entries and a != f:
                    break
        return leaders, seen

    # ---- 共享信息的读写，都经过这里，好知道一个函数的分析取决于什么
    def see(self, kind, table, key):
        value = table.get(key)
        self.reads.setdefault((kind, key), value)
        return value

    def see_set(self, kind, key):
        """members / allocs / same_field / ctors 里的一项。"""
        table = getattr(self, kind)
        value = key in table if kind == "ctors" else table.get(key)
        if (kind, key) not in self.reads:
            self.reads[kind, key] = frozenset(value) if value.__class__ is set else value
        return value

    def put_set(self, kind, key, value=None):
        self.see_set(kind, key)                                          # 写之前是什么样，也算读过
        self.log.append((kind, key, value))
        self.write(kind, key, value)

    def put(self, kind, key, value):
        if kind == "nsrc":                                               # 自己后面还会读：写之前是什么样，也算读过
            self.see(kind, self.nsrc, key)
        self.log.append((kind, key, value))
        self.write(kind, key, value)

    def source(self, pc, text):
        """nsrc 只在最后一轮填；之前先记着，这个函数没读过 nsrc 的话，最后一轮就不用重跑。"""
        if self.recording:
            self.put("nsrc", pc, text)
        else:
            self.sources[pc] = text

    def write(self, kind, key, value):
        if kind == "edges":
            old = self.edges.get(key)
            self.edges[key] = value if old is None else self.lat.join_regs(old, value)
        elif kind == "ctors":
            self.ctors.add(key)
        elif kind == "nsrc":
            self.nsrc[key] = value
        elif kind in ("members", "allocs", "same_field"):
            getattr(self, kind)[key].add(value)
        else:                                                            # rets / fields / globals_
            table = getattr(self, kind)
            table[key] = self.lat.join(table.get(key, BOT), value)

    def known(self, f, state):
        """以前算过、而且输入全都没变的那一次；没有返回 None。"""
        ctors, now = self.ctors, {}
        for one in self.memo.runs.get((f, len(self.entries)), ()):
            if one["state"] != state or self.recording and one["asked"] and not one["final"]:
                continue
            for (kind, key), v in one["reads"].items():
                if kind == "ctors":
                    if (key in ctors) != v:
                        break
                    continue
                get = now.get(kind)
                if get is None:
                    get = now[kind] = getattr(self, kind).get
                if get(key) != v:
                    break
            else:
                return one
        return None

    def ahead(self, funcs):
        """要重算的函数多、又有空着的核时，分给几个子进程先各算各的，只把经过记进 memo。随后照常按次序跑：
        输入和当时看到的一样就直接用，不一样的（被排在前面的函数改过）就地重算，所以结果与一个个算完全相同。"""
        if len(funcs) < AHEAD:
            return
        todo = [f for f in funcs if self.known(f, self.entry_state(f)) is None]
        if len(todo) < AHEAD:
            return
        with spare(CORES) as n:
            pass
        if n < 3:
            return

        def part(some):
            out = []
            for f in some:
                self.run(f)
                out.append((f, self.memo.runs[f, len(self.entries)][0], self.explore(f)[:2]))
            return out, {a: self.tables[a] for a in self.tables.keys() - had}
        had, size = set(self.tables), max(AHEAD // 4, len(todo) // (3 * n) + 1)
        for rows, tables in fork_map(part, [todo[i:i + size] for i in range(0, len(todo), size)]):
            self.tables.update(tables)
            for f, one, seen in rows:
                self.memo.runs.setdefault((f, len(self.entries)), []).insert(0, one)
                self._explored.setdefault((f, len(self.entries)), (*seen, {}))

    def run(self, f):
        state = self.entry_state(f)
        kept = self.memo.runs.setdefault((f, len(self.entries)), [])
        one = self.known(f, state)
        if one is not None:
            for x in one["log"]:
                self.write(*x)
            if self.recording and not one["final"]:
                self.nsrc.update(one["sources"])
        else:
            shared = {n: getattr(self, n) for n in ("escaped", "registered", "unknown_voffs", *LISTS, *SETS, *DICTS, "indirect")}
            for n in shared:
                setattr(self, n, defaultdict(list) if n in LISTS else defaultdict(set) if n in SETS else {} if n in DICTS else [] if n == "indirect" else set())
            self.reads, self.log, self.sources, self.asked = {}, [], {}, False
            self._run(f, state)
            one = dict(state=state, reads=self.reads, log=self.log, **{n: getattr(self, n) for n in ("escaped", "registered", "unknown_voffs")},
                       final=self.recording, asked=self.asked, sources=self.sources, rec={n: getattr(self, n) for n in (*LISTS, *SETS, *DICTS, "indirect")})
            self.__dict__.update(shared)
            kept[2:] = []
            kept.insert(0, one)
        self.regions[f] = self.explore(f)[1]
        for n in ("escaped", "registered", "unknown_voffs"):
            getattr(self, n).update(one[n])
        if self.recording:
            for n in LISTS:
                table = getattr(self, n)
                for a, rows in one["rec"][n].items():
                    table[a].extend(rows)
            for n in SETS:
                table = getattr(self, n)
                for a, rows in one["rec"][n].items():
                    table[a] |= rows
            for n in DICTS:
                getattr(self, n).update(one["rec"][n])
            self.indirect += one["rec"]["indirect"]

    def _run(self, f, state):
        leaders, _, lines = self.explore(f)
        # 每个块首最多留 VARIANTS 个状态：合并会丢掉被调用者保存寄存器（x19–x28）里的已知值时不合并，分路径各跟各的
        # （编译器在不同路径上给 x19 装不同对象，硬合并成 None 后面的虚调用就全成"接收者未知"）。
        states = {f: [state]}
        visits = defaultdict(int)
        work = [(f, 0)]
        while work:
            a, vi = work.pop()
            if visits[(a, vi)] >= BLOCK_VISITS:
                continue
            visits[(a, vi)] += 1
            regs, stack = states[a][vi]
            regs, stack = list(regs), dict(stack)
            line = lines.get(a)
            if line is None:
                line = lines[a] = self.line(f, a, leaders)
            succ = self.block(f, line, regs, stack)
            for t in succ:
                new = (tuple(regs), stack)
                lst = states.get(t)
                if lst is None:
                    states[t] = [new]
                    work.append((t, 0))
                    continue
                for i, old in enumerate(lst):
                    j = self.lat.join_state(old, new)
                    if j == old:
                        break                                         # 已被覆盖
                    for x, y, z in zip(j[0][19:29], old[0][19:29], new[0][19:29]):
                        if x is None and (y is not None or z is not None):
                            break                                     # 这个寄存器里的已知值会丢：不合并，看下一个状态
                    else:
                        lst[i] = j
                        work.append((t, i))
                        break
                else:
                    if len(lst) < VARIANTS:
                        lst.append(new)
                        work.append((t, len(lst) - 1))
                    else:
                        j = self.lat.join_state(lst[0], new)
                        if j != lst[0]:
                            lst[0] = j
                            work.append((t, 0))

    def line(self, f, a, leaders):
        """从块首 a 起的直线段：([(地址, 解码)], 结束处的 (地址, 解码))；后者的解码为 None 表示走到别处：地址是下一个块首，None 是走不下去。"""
        code, steps = self.code, []
        while True:
            if not code.contains(a):
                return steps, (None, None)
            d = code.dec(a)
            if d[0] in ("b", "bcond", "cbz", "tbz", "ret", "br", "stop"):
                return steps, (a, d)
            steps.append((a, d))
            a += 4
            if a in self.entries and a != f:
                return steps, (None, None)                        # 落进下一个函数：前面多半是 noreturn 调用，不当尾调用
            if a in leaders:
                return steps, (a, None)

    def block(self, f, line, regs, stack):
        code, (steps, (a, d)) = self.code, line
        for pc, x in steps:
            self.step(pc, x, regs, stack)
        if d is None:
            return [] if a is None else [a]
        k = d[0]
        if k in ("b", "bcond", "cbz", "tbz"):
            t = d[-1]
            out = []
            if code.contains(t):
                if t in self.entries and t != f:
                    self.tail(f, t, regs)
                else:
                    out.append(t)
            if k != "b":
                out.append(a + 4)
            return out
        if k == "ret":
            self.ret(f, regs[0])
        elif k == "br":
            jt = self.jump_table(a)
            if jt:
                return [t for t in dict.fromkeys(jt) if not (t in self.entries and t != f)]
            self.indirect_call(a, regs, d[1], tail=True)
        return []

    # ---- 单条指令
    def step(self, pc, d, regs, stack):
        k = d[0]
        if k == "mem":
            self.mem(pc, d, regs, stack)
        elif k == "adrp" or k == "adr":
            regs[d[1]] = ("c", d[2]) if d[1] != 31 else None
        elif k == "addi":
            self.addi(pc, d, regs)
        elif k == "movr":
            if d[1] != 31:
                regs[d[1]] = (regs[d[2]] if d[2] != 31 else ("c", 0)) if d[3] else None
        elif k in ("movz", "movn"):
            if d[1] != 31:
                regs[d[1]] = ("c", d[2])
        elif k == "movk":
            v = regs[d[1]]
            regs[d[1]] = ("c", (v[1] & ~(0xffff << (16 * d[3]))) | (d[2] << (16 * d[3]))) if v and v[0] == "c" else None
        elif k == "addr":
            rd, rn, rm, sub, s = d[1], d[2], d[3], d[4], d[5]
            v = None
            if not sub and not s:
                for x, y in ((rn, rm), (rm, rn)):
                    b = regs[x] if x != 31 else regs[31]
                    if x != 31:
                        self.bases[pc].add(b)
                    if b and b[0] in ("o", "x"):
                        c = regs[y] if y != 31 else None
                        if c is not None and c[0] == "c" and c[1] >= 0x100:      # 小常量是数组下标（循环第一轮），不是字段偏移
                            v = ("i", b[1], c[1], b[2]) if b[0] == "o" and c[1] else None   # 对象+常量 = 成员地址；数组元素+常量之后的立即数不再是对象偏移
                        else:
                            v = ("x", b[1], b[2])
                        if y != 31:
                            self.reg_site(pc, b, y, regs)
                        break
                    if b and b[0] in ("i", "y") and y != 31 and not (regs[y] and regs[y][0] == "c"):      # 内嵌数组[下标]：再往后取仍是同一个对象的字段
                        v = ("y", b[1], b[2], b[3])
                        break
            if rd != 31 or not s:
                regs[rd] = v
        elif k == "bl":
            self.call(pc, d[1], regs, stack)
        elif k == "blr":
            self.pass_stack(regs[:ARGS], stack)
            r = self.indirect_call(pc, regs, d[1], tail=False)
            self.clobber(regs, stack, r if r is not None else ("n", pc))
        elif k == "other":
            w = self.code.word(pc)
            ra = (w >> 10) & 31
            v = None
            if (w & 0xffe08000) in (0x9b000000, 0x9b200000, 0x9ba00000) and ra != 31:   # madd/smaddl/umaddl xD, 下标, 步长, 对象：this + 下标×步长
                b = regs[ra]
                v = ("x", b[1], b[2]) if b and b[0] in ("o", "x") else None
            elif (w & 0x7f8003e0) == 0x320003e0 and w & 31 != 31:   # orr wD, wzr, #位图 = mov 立即数
                c = mov_w3((w & 0x7fffffe0) | 3)
                v = ("c", c) if c is not None else None
            for r in d[1]:
                regs[r] = v

    def reg_site(self, pc, base, idx, regs):
        c = regs[idx]
        self.reg_uses[pc].add((base[1], idx, base[2]))
        if c is not None and c[0] == "c":
            self.reg_sites[pc].add((base[1], c[1], idx, base[2]))

    def addi(self, pc, d, regs):
        _, rd, rn, imm, sub, s, sf = d
        if s:
            if rd != 31:
                regs[rd] = None
            return
        v = regs[rn]
        self.bases[pc].add(v)
        res = None
        if sf and v is not None:
            t = v[0]
            if t == "c":
                res = ("c", v[1] - imm if sub else v[1] + imm)
            elif t == "s":
                res = ("s", v[1] - imm if sub else v[1] + imm)
            elif t == "o" and not sub:
                if imm == 0:
                    res = v
                else:
                    res = ("i", v[1], imm, v[2])
                    self.field_sites[pc].append((v[1], imm, "add", "o", v[2]))
            elif t == "x" and not sub and imm:                     # &对象->数组[下标]
                self.field_sites[pc].append((v[1], imm, "add", "x", v[2]))
            elif t == "i" and not sub:
                res = ("i", v[1], v[2] + imm, v[3])
                self.field_spans[pc].append((v[1], v[2], v[2] + imm))
            elif t == "y" and not sub and imm:
                self.field_spans[pc].append((v[1], v[2], v[2] + imm))
            elif t == "i" and sub and imm <= v[2]:                 # 次级基类子对象指针减回主对象
                res = ("o", v[1], v[3]) if v[2] == imm else ("i", v[1], v[2] - imm, v[3])
                self.field_spans[pc].append((v[1], v[2], v[2] - imm))
            elif t == "v" and not sub:
                res = ("v", v[1], v[2], v[3] + imm)
            elif t in ("e", "n", "p", "q") and v[1] is not None:
                res = field_address(v, -imm if sub else imm)
        regs[rd] = res

    def mem(self, pc, d, regs, stack):
        _, load, rt, rt2, rn, off, size, form, simd, signed, wback = d
        if form == "lit":
            if rt is not None:
                regs[rt] = None
            return
        if form == "reg":
            base = regs[rn]
            self.bases[pc].add(base)
            if base and base[0] in ("o", "x") and off != 31 and not (self.code.word(pc) >> 12) & 1:
                self.reg_site(pc, base, off, regs)
            if load and rt is not None:
                regs[rt] = self.element(base[1], base[2]) if base and base[0] == "i" and size == 8 and not simd else None      # &对象->数组 再加下标
            if not load:
                self.pass_stack((base,), stack)
            return
        if form == "excl":
            if load:
                for r in (rt, rt2):
                    if r is not None and r != 31:
                        regs[r] = None
            elif rt2 is not None and rt2 != 31:
                regs[rt2] = None
            return
        base = regs[rn]
        self.bases[pc].add(base)
        acc = 0 if form in ("post", "pairpost", "multi") else off
        pair = form.startswith("pair")
        # 记录字段访问 / 虚表槽读取
        if base is not None:
            t = base[0]
            if t == "o" or t == "x":
                if acc > 0 or t == "x" and acc == 0:                  # 对象+寄存器再减立即数：基准偏移在寄存器里（mov 那条已平移），这里不动
                    self.field_sites[pc].append((base[1], acc, size * (2 if pair else 1), t, base[2]))
            elif t in ("i", "y"):
                self.field_spans[pc].append((base[1], base[2], base[2] + acc + (size if pair else 0)))
        if base is not None and load and not simd and size == 8:
            if base[0] == "v":
                for kk in ((0, 1) if pair else (0,)):
                    self.slot_sites[pc].append((base[1], base[3] + acc + kk * size, base[2]))
            elif base[0] == "a" and acc and not pair:
                self.slot_sites[pc].append((None, acc, L))
                self.unknown_src[pc] = base[2] if len(base) > 2 else None
        if load:
            for kk, r in ((0, rt), (1, rt2)):
                if r is None or r == 31:
                    continue
                if size != 8 or signed or simd:
                    regs[r] = None
                    continue
                v = regs[r] = ("o", PORT.LOAD_SEEDS[pc], M) if pc in PORT.LOAD_SEEDS and not kk else self.loaded(pc, base, acc + kk * size, stack)
                if v is not None and v[0] == "p" and not kk and self.see("load_pins", self.load_pins, pc):
                    regs[r] = ("o", self.load_pins[pc], M)
                if base is not None and (ident(base) or base[0] == "q"):     # 同一个未知对象的同一个字段，处处同一个类型
                    key = field_address(base, acc + kk * size)
                    if v is not None and v[0] in ("p", "o"):
                        if regs[r][0] == "o":
                            self.put_set("same_field", key, regs[r][1])
                        elif len(told := self.see_set("same_field", key) or ()) == 1:
                            regs[r] = ("o", next(iter(told)), M)
        else:
            if size == 8 and not simd:
                vals = [(0, rt)] + ([(1, rt2)] if pair else [])
                for kk, r in vals:
                    if r is None:
                        continue
                    v = ("c", 0) if r == 31 else regs[r]
                    self.stored(pc, rn, base, acc + kk * size, v, regs, stack)
            elif base is not None and base[0] == "s":
                lo = base[1] + acc
                for key in [x for x in stack if isinstance(x, int) and lo - 8 < x < lo + size * (2 if pair else 1)]:
                    del stack[key]
            if base is not None and base[0] != "s" and not simd:
                for kk, r in ((0, rt), (1, rt2)):
                    if r is not None and r != 31:
                        self.note_escape(regs[r], stack)
        if wback:
            v = regs[rn] if rn != 31 else regs[31]
            if v is not None and v[0] in ("s", "c"):
                regs[rn] = (v[0], v[1] + off)
            elif v is not None and v[0] == "i" and 0 <= v[2] + off:       # ldr xN,[xM,#-k]! 把次级子对象指针原地改回主对象指针
                regs[rn] = ("o", v[1], v[3]) if v[2] + off == 0 else ("i", v[1], v[2] + off, v[3])
            elif v is not None and v[0] == "o" and off > 0:               # ldr xN,[xM,#k]! 把对象指针原地改成内嵌成员指针
                regs[rn] = ("i", v[1], off, v[2])
            elif ident(v) or v is not None and v[0] == "q":
                regs[rn] = field_address(v, off)
            else:
                regs[rn] = None

    def loaded(self, pc, base, off, stack):
        if base is None:
            return ("a", pc, "none") if off == 0 else ("p", pc, "unk")
        t = base[0]
        if t == "s":
            return stack.get(base[1] + off)
        if t == "x":                                                # this+寄存器（成员数组元素）：同一函数里先存后取的字段值（如 this[0] = 加速器指针）
            return stack.get(("m", base, off)) or self.element(base[1], off) or ("p", pc, "obj")
        if t == "y":
            return self.element(base[1], base[2] + off) or ("p", pc, "obj")
        if t == "o":
            if off == 0:
                if is_heap(base):                                   # 匿名结构的头 8 字节是普通字段，不是虚表
                    return self.field_type(base[1], 0) or ("a", pc, "heap")
                return ("v", base[1], base[2], 0)
            m = self.member(("i", base[1], off, base[2]))
            if m[0] == "o":
                return ("v", m[1], m[2], 0)                        # 成员对象的虚表指针
            return self.field_type(base[1], off) or ("p", pc, "obj")
        if t == "v":
            return ("f", base[1], base[3] + off, base[2], pc)
        if t == "i":
            if base[2] + off == 0:
                return ("v", base[1], base[3], 0)                  # 子对象指针往回取到主对象的虚表指针
            m = self.member(("i", base[1], base[2] + off, base[3]))
            if m[0] == "o":
                return ("v", m[1], m[2], 0)
            return self.field_type(base[1], base[2] + off) or ("p", pc, "obj")
        if t == "c":
            a = base[1] + off
            if off == 0 and self.h.get("meta_class") and self.h["meta_class"](base[1]):
                return ("v", "OSMetaClass", M, 0)               # 元类对象的虚表指针：它是 OSMetaClass 的子类实例，虚调用按 OSMetaClass 槽映射
            g = self.see("prev_globals", self.prev_globals, a)
            if g:
                return cap(g, M)
            cl = self.h.get("const_load")
            v = cl(a) if cl else None
            return v if v is not None else ("p", pc, "obj")
        if t in ("p", "f", "a", "n", "e"):
            if ident(base) and ("m", base, off) in stack:             # 对象类型不明，但同一函数里刚往这个字段存过类型明确的对象
                return stack[("m", base, off)]
            if off == 0:
                src = f"arg{base[1][1]}" if t == "e" else ("ret" if t == "n" else "field" if t == "p" and base[2] == "obj"
                                                          else "deref" if t in ("a", "f") else "load")
                if src == "ret":
                    self.asked = True
                    src = "ret:" + str(self.see("nsrc", self.nsrc, base[1]) or "inside")
                return ("a", pc, src)                             # 偏移 0：可能是虚表，也可能是指针的指针
            return ("f", None, off, L, pc) if t == "a" else ("p", pc, "unk")
        if t == "q":
            return ("p", pc, "unk")
        return ("p", pc, "obj")

    def stored(self, pc, rn, base, off, v, regs, stack):
        t = base[0] if base is not None else None
        if t == "s":
            key = base[1] + off
            for x in [x for x in stack if isinstance(x, int) and key - 8 < x < key + 8 and x != key]:
                del stack[x]
            if v is None:
                stack.pop(key, None)
            else:
                stack[key] = v
            return
        if t == "x":
            key = ("m", base, off)
            if v is None:
                stack.pop(key, None)
            else:
                stack[key] = v
            return
        vt = self.h.get("vtable_class")
        if off == 0 and v is not None and v[0] == "c" and vt:        # 写虚表 = 构造：基址就是这个类的对象
            cls = vt(v[1])
            if cls:
                if base is not None and base[0] == "i":
                    self.put_set("members", (self.owner_of(base[1], base[2]), base[2]), cls)
                if is_heap(base):
                    self.put_set("allocs", int(base[1][len(HEAP):], 16), cls)
                    self.alias(regs, stack, base, ("o", cls, H))
                elif ident(base):
                    if base[0] == "e" and base[1][1] == 0:
                        self.put_set("ctors", base[1][0])
                    if base[0] == "n":
                        self.put_set("allocs", base[1], cls)              # 这个调用（new）分配的是 cls 的对象
                    self.alias(regs, stack, base, ("o", cls, H))
                elif base is not None and base[0] == "o" and base[1] != cls and self.lat.lca(base[1], cls) == base[1]:
                    self.alias(regs, stack, base, ("o", cls, H))       # 基类构造返回 this 后写子类虚表：这个对象的其它副本（new 的结果寄存器等）也是子类
                regs[rn] = ("o", cls, H)
                return
        if is_heap(base):                                            # 存进去的东西类型不明（空指针除外）就不再认这个字段：同一结构的字段必须处处一致
            if v != ("c", 0):
                key = (base[1], off)
                v = cap(v, M) if v is not None and v[0] == "o" else None
                self.put("fields", key, v)
            return
        if ident(base):
            if v is not None and v[0] == "o":
                stack[("m", base, off)] = cap(v, M)
            else:
                stack.pop(("m", base, off), None)
        if t == "o" and off and v is not None and v[0] == "c" and vt and self.reg is not None:      # 直接写 [外层+off] 的成员虚表
            cls = vt(v[1])
            if cls:
                self.put_set("members", (self.owner_of(base[1], off), off), cls)
        if t in ("o", "i") and v is not None and v[0] == "o" and self.reg is not None:
            if t == "i":
                off += base[2]
            key = (self.owner_of(base[1], off), off)
            self.put("fields", key, cap(v, M))
        if t == "c" and v is not None and v[0] == "o":
            ds = self.h.get("data_segment")
            if ds and ds(base[1] + off):
                a = base[1] + off
                self.put("globals_", a, cap(v, M))

    def member(self, v):
        """指向外层对象内部的指针：那里嵌着哪个成员对象就换成那个类（同一个成员类会嵌在几个外层类里，按外层类合流只会得到"未知"）。"""
        if v is None or v is BOT or v[0] != "i" or self.reg is None:
            return v
        found = self.see_set("members", (self.owner_of(v[1], v[2]), v[2]))
        best = max(found, key=lambda c: len(list(self.reg.chain(c)))) if found else None
        return ("o", best, min(v[3], M)) if best and all(self.lat.lca(c, best) == c for c in found) else v

    def owner_of(self, cls, off):
        reg = self.reg
        best = cls
        for c in reg.chain(cls):
            s = reg.size12(c)
            if s is None or s <= off:
                break
            best = c
        return best

    def element(self, cls, off):
        """成员数组的元素：只认登记过类型的数组开头。"""
        seed = next((PORT.FIELD_SEEDS[(c, off)] for c in (self.reg.chain(cls) if self.reg else ()) if (c, off) in PORT.FIELD_SEEDS), None)
        return ("o", seed, M) if seed else None

    def field_type(self, cls, off):
        if self.reg is None:
            return None
        owner = self.owner_of(cls, off)
        v = self.see("prev_fields", self.prev_fields, (owner, off))
        seed = next((PORT.FIELD_SEEDS[(c, off)] for c in self.reg.chain(cls) if (c, off) in PORT.FIELD_SEEDS), None) or PORT.FIELD_SEEDS.get((owner, off))
        if seed and (v is None or v[0] == "o" and self.lat.lca(v[1], seed) == v[1]):     # 类型流只推到基类（形参声明成 IOService *）时，种子更具体
            v = ("o", seed, M)
        return cap(v, M) if v else None

    def note_escape(self, v, stack):
        if v is None:
            return
        if v[0] == "c" and v[1] in self.entries:
            self.escaped.add(v[1])

    def alias(self, regs, stack, old, new):
        for r in range(31):
            if regs[r] == old:
                regs[r] = new
        for key, v in list(stack.items()):
            if v == old:
                stack[key] = new

    def clobber(self, regs, stack, result):
        for r in range(1, 19):
            regs[r] = None
        regs[30] = None
        regs[0] = result

    def args(self, regs):
        return tuple(None if v is not None and v is not BOT and v[0] == "q" else v for v in regs[:ARGS])

    @staticmethod
    def pass_stack(args, stack):
        """栈地址当参数传出去：被调函数能改的只有这个地址往上的缓冲区，下面编译器存寄存器的槽不受影响
        （上机：AppleBCMWLANJoinManager 存在 sp+0x58 的核心对象地址被连同整帧忘掉，后面 [核心+0x2598] 三处漏改）。"""
        low = min((a[1] for a in args if a is not None and a[0] == "s"), default=None)
        if low is not None:
            for key in [k for k in stack if not isinstance(k, int) or k > low - 8]:
                del stack[key]

    # ---- 调用
    def call(self, pc, target, regs, stack):
        args = self.args(regs)
        if target in self.ptmf:
            self.ptmf_this[pc].add(args[0])
        result = None
        self.pass_stack(args, stack)
        inside = self.code.contains(target)
        if inside:
            if target in self.entries:
                self.edge(target, args, M)
            r = self.see("prev_rets", self.prev_rets, target)
            result = cap(r, M) if r else None
            for a in args:
                self.note_escape(a, None)
        else:
            name = self.h["ext_name"](target) if "ext_name" in self.h else None
            result = ("o", PORT.EXT_RET[target], M) if target in PORT.EXT_RET else self.ext_result(name, args)
            self.callbacks(name, args)
            if result is None:
                self.source(pc, name or f"ext@{target:#x}")
        b = args[0]
        if result is not None and result[0] == "o" and (ident(b) or is_heap(b) and result[1] != b[1]) and inside and not is_heap(result) \
                and self.see_set("ctors", target):                            # 只有构造函数返回的才是 this；普通方法返回别的对象（字典等）不能反过来改 this 的类型
            if b[0] == "e" and b[1][1] == 0:
                self.put_set("ctors", b[1][0])
            if b[0] == "n":
                self.put_set("allocs", b[1], result[1])
            elif is_heap(b):
                self.put_set("allocs", int(b[1][len(HEAP):], 16), result[1])
            self.alias(regs, stack, b, result)                   # new 之后调构造：同一对象的其它副本一起换成构造出来的类
        if b is not None and b is not BOT and b[0] == "i" and inside and self.see_set("ctors", target) and result is not None and result[0] == "o":
            self.put_set("members", (self.owner_of(b[1], b[2]), b[2]), result[1])
        if result is None:
            result = self.built(pc)
        if result is None and not inside and self.reg is not None and name in ALLOCATORS and not self.see_set("allocs", pc) \
                and args[0] is not None and args[0][0] == "c":
            result = ("o", f"{HEAP}{pc:#x}", M)
        if pc in PORT.CALL_SEEDS:
            result = ("o", PORT.CALL_SEEDS[pc], M)
        if result is None and self.see("ret_pins", self.ret_pins, pc):
            result = ("o", self.ret_pins[pc], M)
        self.clobber(regs, stack, result if result is not None else ("n", pc))

    def built(self, pc):
        """上一轮看到这个调用（new/保留基类的构造）返回的对象后来写了哪个类的虚表：写虚表之前的字段访问也按这个类算。"""
        cs = self.see_set("allocs", pc)
        if not cs or self.reg is None:
            return None
        best = max(cs, key=lambda c: len(list(self.reg.chain(c))))
        return ("o", best, M) if all(self.lat.lca(c, best) == c for c in cs) else None

    def edge(self, target, args, conf):
        args = tuple(self.member(a) for a in args)
        args = tuple(a if a is BOT else cap(a, conf) if a is not None and a[0] in ("o", "v", "i", "x") else
                     (a if a is not None and a[0] == "c" else None) for a in args)
        self.put("edges", target, args)

    def tail(self, f, t, regs):
        self.edge(t, self.args(regs), M)
        r = self.see("prev_rets", self.prev_rets, t)
        self.ret(f, cap(r, M) if r else None)

    def ret(self, f, v):
        v = v if v is not None and v[0] == "o" else None
        if f in self.pinned_ret and (v is None or v[0] != "o"):
            v = ("o", self.pinned_ret[f], M)
        self.put("rets", f, v)

    def ext_result(self, name, args):
        if not name or self.reg is None:
            return None
        q = qualname(name)
        if not q:
            return None
        cls, meth, _, structor, _ = q
        if structor:
            a = args[0]
            return a if a is not None and a[0] == "o" else None
        if cls == "OSMetaClassBase" and meth == "safeMetaCast":
            m = args[1]
            mc = self.h.get("meta_class")
            if m is not None and m[0] == "c" and mc:
                c = mc(m[1])
                return ("o", c, H) if c else None
            return None
        full = f"{cls}::{meth}" if cls else meth
        if full in FACTORY:
            return ("o", FACTORY[full], H)
        if cls and meth.startswith("with") and self.reg.size12(cls):
            return ("o", cls, H)
        return None

    def callbacks(self, name, args, method=None, receiver=None):
        key = None
        if method and "@" + method in CALLBACKS:
            if method != "runAction" or (receiver and self.reg and self.reg.derives(receiver, "IOWorkLoop")):
                key = "@" + method
        elif name:
            q = qualname(name)
            full = (f"{q[0]}::{q[1]}" if q[0] else q[1]) if q else name.lstrip("_")
            if full in CALLBACKS:
                key = full
        if not key:
            for a in args:
                self.note_escape(a, None)
            return
        used = set()
        for at, src in CALLBACKS[key]:
            fn = args[at]
            used.add(at)
            if fn is None or fn[0] != "c" or fn[1] not in self.entries:
                continue
            self.registered.add(fn[1])
            cb = []
            for s_ in src:
                if s_ is None:
                    cb.append(None)
                elif isinstance(s_, str):
                    cb.append(("o", s_, M))
                else:
                    cb.append(args[s_])
            cb = tuple(cb + [None] * (ARGS - len(cb)))
            self.edge(fn[1], cb, M)
        for i, a in enumerate(args):
            if i not in used:
                self.note_escape(a, None)

    def indirect_call(self, pc, regs, rn, tail):
        fn = regs[rn]
        args = self.args(regs)
        if fn is not None and fn[0] == "f":
            if fn[4] is not None:
                self.calls[fn[4]] = pc
            if fn[1] is None:
                self.unknown_voffs.add(fn[2])
            else:
                for g in self.vimpls.get((fn[1], fn[2]), ()):
                    self.edge(g, (BOT,) + args[1:], M)           # 虚派发：x0 是实现所属类的实例，不拿接收者类型去合
            meth = self.h["slot_method"](fn[1], fn[2]) if "slot_method" in self.h and fn[1] else None
            q = qualname(meth) if meth else None
            mname = q[1] if q else None
            self.callbacks(None, args, method=mname, receiver=fn[1])
            if mname not in VGETTER:
                self.source(pc, f"virtual {q[0]}::{mname}" if q else f"virtual {fn[1]}+{fn[2]:#x}")
            made = next((PORT.SLOT_RET[(c, fn[2])] for c in self.reg.chain(fn[1]) if (c, fn[2]) in PORT.SLOT_RET), None) if fn[1] and self.reg is not None else None
            if made:
                return ("o", made, M)
            return ("o", VGETTER[mname], M) if mname in VGETTER else None
        kind = fn[2] if fn is not None and fn[0] == "p" else ("const" if fn is not None and fn[0] == "c" else
                                                              "a" if fn is not None and fn[0] == "a" else "unk")
        self.indirect.append((pc, fn[1] if fn is not None and fn[0] == "p" else None, kind))
        for a in args:
            self.note_escape(a, None)
        return None

    # ---- 全过程
    def solve(self, memo=None):
        (memo or self.memo).bind(self)
        funcs = sorted(self.entries)
        for _ in range(ROUNDS):
            self.edges, self.rets, self.fields, self.globals_ = {}, {}, {}, {}
            self.unknown_voffs = set()
            self.ahead(funcs)
            for f in funcs:
                self.run(f)
            done = (self.edges == self.prev_edges and self.rets == self.prev_rets and
                    self.fields == self.prev_fields and self.globals_ == self.prev_globals and
                    self.unknown_voffs == self.prev_unknown_voffs)
            self.prev_edges, self.prev_rets = self.edges, self.rets
            self.prev_fields, self.prev_globals = self.fields, self.globals_
            self.prev_unknown_voffs = self.unknown_voffs
            if done:
                break
        self.recording = True
        self.edges, self.rets, self.fields, self.globals_ = {}, {}, {}, {}
        for f in funcs:
            self.run(f)
