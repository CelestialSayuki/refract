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
数据流在 flow.c 里跑，这里备种子、入口、跳转表和外部函数的类型。
"""
import bisect
import ctypes
import struct
from collections import defaultdict
from ctypes import CFUNCTYPE, POINTER, c_int, c_int64, c_uint64, c_void_p
from functools import cached_property
from pathlib import Path

import numpy as np

from core import native
from patches.lib.epitaxy import isa, relocate
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.rewrite_isa import decode

PORT = port.current()

ROUNDS = 5
ARGS = 8
MASK = (1 << 64) - 1


class _Bottom(str):
    """还没有任何来源的值。只有一个，用 is 比。"""
    __slots__ = ()


BOT = _Bottom("bot")
HEAP = "plain@heap:"                               # 固定大小的匿名堆结构（IOMalloc/new，不写虚表）：每个分配点当一个私有类，只为跟踪存在它字段里的对象指针
ALLOCATORS = {"_IOMalloc", "_IOMallocZero", "__Znwm", "__Znam", "_kern_os_malloc"}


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


# ---------------------------------------------------------------- 引擎

class Code:
    def __init__(self, chunks):
        self.chunks = [(b, np.frombuffer(r[:len(r) // 4 * 4], dtype="<u4")) for b, r in chunks]
        self._spans = [(b, b + 4 * len(w), w.tolist()) for b, w in self.chunks]
        self._dec = {}
        self.noreturn = set()                  # 不返回的外部函数（___stack_chk_fail；12 的 _panic 没标 noreturn，后面照常有代码，不算）：bl 它们之后不是顺序执行，而常常是下一个函数的开头

    @cached_property
    def numbers(self):
        """[(基址, 每条指令用到的寄存器号)]，见 relocate.numbers。"""
        return [(b, relocate.numbers(w)) for b, w in self.chunks]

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


class Classes:
    """类 ↔ 编号，跟着类注册表走，同一份注册表的各次分析共用。"""

    def __init__(self, reg):
        self.reg, self.names, self.ids, self.chains = reg, [], {}, {}

    def id(self, name):
        known = self.ids.get(name)
        if known is None:
            known = self.ids[name] = len(self.names)
            self.names.append(name)
        return known

    def chain(self, cls):
        """[祖先个数, 匿名堆结构的分配点, 类, 大小, 父类, 大小, …]，由近到远。"""
        if cls not in self.chains:
            name, row = self.names[cls], []
            for c in self.reg.chain(name):
                size = self.reg.size12(c)
                row += self.id(c), -1 if size is None else size
            site = int(name[len(HEAP):], 16) if name.startswith(HEAP) else 0
            self.chains[cls] = np.array([len(row) // 2, site - (site >> 63 << 64), *row], np.int64)
        return self.chains[cls].ctypes.data


def _callbacks(classes):
    """CALLBACKS 摊平成 flow.c 要的样子，和 {名字: 第几个}。"""
    rows, at, index = [], [], {}
    for name, entries in CALLBACKS.items():
        index[name] = len(at)
        at.append(len(CALLBACKS) + len(rows))
        rows.append(len(entries))
        for argument, source in entries:
            rows += argument, len(source), *(-1 if s is None else -2 - classes.id(s) if isinstance(s, str) else s for s in source)
    return np.array(at + rows, np.int64), index


class _Outside(ctypes.Structure):
    _fields_ = [(n, c_int64) for n in ("text", "kind", "cls", "callback", "allocator", "forced")]


class _Method(ctypes.Structure):
    _fields_ = [(n, c_int64) for n in ("text", "cls", "callback", "forced")]


_ASKS = dict(chain=CFUNCTYPE(c_void_p, c_int64), outside=CFUNCTYPE(None, c_uint64, POINTER(_Outside)), method=CFUNCTYPE(None, c_int64, c_int64, POINTER(_Method)),
             vtable=CFUNCTYPE(c_int64, c_uint64), meta=CFUNCTYPE(c_int64, c_uint64), heap=CFUNCTYPE(c_int64, c_uint64), writable=CFUNCTYPE(c_int64, c_uint64),
             constant=CFUNCTYPE(c_int64, c_uint64, POINTER(c_uint64)), table=CFUNCTYPE(c_int64, c_uint64, POINTER(c_void_p)))


class _Ask(ctypes.Structure):
    _fields_ = list(_ASKS.items())


def _load():
    p, n, i, u = c_void_p, c_int64, c_int, c_uint64
    return native.load(Path(__file__).parents[1], {
        "flow_new": (p, [p, p, p, p, n, p, n, p, n]), "flow_free": (None, [p]), "flow_seeds": (None, [p, p, p, n]), "flow_pins": (None, [p, p, p, p, n]),
        "flow_mark": (None, [p, i, p, n]), "flow_types": (None, [p, i, p, p, p, n]), "flow_ptmf": (None, [p, p, n]), "flow_sticky": (None, [p, n]), "flow_lists": (None, [p, i, p, p, p, p, n]),
        "flow_solve": (None, [p, i]), "flow_run": (None, [p, u]), "flow_covered": (i, [p, u]), "flow_reach": (n, [p, p]), "flow_this": (n, [p, u]),
        "flow_values": (n, [p, n, p]), "flow_records": (p, [p, i, POINTER(n)]), "flow_accesses": (n, [p, p, p, POINTER(n)])})


LIB = _load()
SITES = dict(slot_sites=4, field_sites=6, field_spans=4, reg_uses=4, reg_sites=6, bases=2, ptmf_this=2, calls=2, indirect=3, unknown_src=2, nsrc=2)      # 每行几列
_SOURCES = ("none", "merge", "heap", "field", "deref", "load", "ret:inside")


def _longs(rows, dtype=np.int64):
    return np.array(rows, dtype)


class Engine:
    """一个 kext 的分析：种子、入口、跳转表在这里备好，数据流在 flow.c 里跑。

    hooks：ext_name(12 目标) → 13 符号；const_load(地址) → 值；vtable_class(虚表 slot0 地址) → 类名；
    meta_class(元类对象) → 类名；data_segment(地址) → 是否可写全局区；slot_method(类, 槽偏移) → 13 符号；read(地址, 长度)。"""

    def __init__(self, code, reg, hooks):
        self.code, self.reg, self.h = code, reg, hooks
        self.entries = set()
        self.ptmf = set()                      # _ptmf2ptf 的地址
        self.load_pins, self.ret_pins = {}, {}  # ldr / 调用地址 → 类（字段集合定出的，见 infer.py；类型流自己推得出时不用）
        self.pinned_ret = {}                   # 函数 → 返回值类（签名串里的 `T *` 返回类型）
        self.pinned = {}                       # 函数 → {参数下标: 类型}：人工核实的参数类型，不被"同槽有接收者不明的虚调用"之类的放宽冲掉
        self.seeds = defaultdict(list)         # 函数 → [参数元组]
        self.unknown_in = set()                # 有"全未知"入边的函数
        self.registered, self.addr_taken = set(), set()
        self.newslot = {}                      # 本 kext 新增槽的实现函数 → {槽偏移}（参数只来自 kext 内的虚调用）
        self.vimpls = {}                       # (类, 槽偏移) → 本 kext 里可能被派发到的实现函数
        self.tables = {}                       # br 地址 → 跳转目标
        self.classes = reg.__dict__.get("_flow_classes") or reg.__dict__.setdefault("_flow_classes", Classes(reg))
        self.handle, self._texts, self._text_ids, self._failed, self._values = None, [], {}, None, []

    def __del__(self):
        if self.handle:
            LIB.flow_free(self.handle)

    # ---- 准备
    def add_entry(self, f, args=None, unknown=False):
        if not self.code.contains(f):
            return
        self.entries.add(f)
        if args is not None:
            self.seeds[f].append(args)
        if unknown:
            self.unknown_in.add(f)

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

    # ---- flow.c 来问的
    def _text(self, text):
        known = self._text_ids.get(text)
        if known is None:
            known = self._text_ids[text] = len(self._texts)
            self._texts.append(text)
        return known

    def _outside(self, target, out):
        """外部函数：返回什么，是不是注册回调的。"""
        out, name = out[0], self.h["ext_name"](target)
        q = qualname(name) if name else None
        out.text, out.kind, out.cls, out.callback = self._text(name or f"ext@{target:#x}"), 0, -1, -1
        out.allocator, out.forced = name in ALLOCATORS, self.classes.id(PORT.EXT_RET[target]) if target in PORT.EXT_RET else -1
        if name:
            out.callback = self._registers.get((f"{q[0]}::{q[1]}" if q[0] else q[1]) if q else name.lstrip("_"), -1)
        if not q:
            return
        cls, method, _, structor, _ = q
        full = f"{cls}::{method}" if cls else method
        if structor:
            out.kind = 1
        elif full == "OSMetaClassBase::safeMetaCast":
            out.kind = 2
        elif full in FACTORY or cls and method.startswith("with") and self.reg.size12(cls):
            out.kind, out.cls = 3, self.classes.id(FACTORY.get(full, cls))

    def _method(self, cls, offset, out):
        """经虚表调用：返回什么，是不是注册回调的。"""
        out, name = out[0], self.classes.names[cls] if cls >= 0 else None
        q = qualname(self.h["slot_method"](name, offset)) if name else None
        method = q[1] if q else None
        out.callback = -1
        if method and "@" + method in CALLBACKS and (method != "runAction" or self.reg.derives(name, "IOWorkLoop")):
            out.callback = self._registers["@" + method]
        out.text = -1 if method in VGETTER else self._text(f"virtual {q[0]}::{method}" if q else f"virtual {name}+{offset:#x}")
        out.cls = self.classes.id(VGETTER[method]) if method in VGETTER else -1
        made = next((PORT.SLOT_RET[c, offset] for c in self.reg.chain(name) if (c, offset) in PORT.SLOT_RET), None) if name else None
        out.forced = self.classes.id(made) if made else -1

    def _constant(self, address, out):
        v = self.h["const_load"](address)
        if v is None:
            return 0
        out[0] = v[1]
        return 1

    def _table(self, pc, out):
        rows = np.array(self.jump_table(pc) or (), np.uint64)
        self._keep = rows
        out[0] = rows.ctypes.data
        return len(rows)

    def _asks(self):
        def guard(f, default):
            def asked(*args):
                try:
                    return f(*args)
                except Exception as e:                                   # noqa: BLE001 —— C 那边接不住，回来再抛
                    self._failed = self._failed or e
                    return default
            return asked
        named = lambda hook: lambda a: self.classes.id(name) if (name := self.h[hook](a)) else -1
        found = dict(chain=self.classes.chain, outside=self._outside, method=self._method, vtable=named("vtable_class"), meta=named("meta_class"),
                     heap=lambda pc: self.classes.id(f"{HEAP}{pc:#x}"), writable=lambda a: int(self.h["data_segment"](a)), constant=self._constant, table=self._table)
        return _Ask(**{k: _ASKS[k](guard(f, 0)) for k, f in found.items()})

    # ---- 全过程
    def _row(self, v):
        """种子里的一个类型 → [种类, 类, 偏移, 把握]。"""
        if v is None or v is BOT:
            return 0 if v is None else 1, 0, 0, 0
        return (2, self.classes.id(v[1]), 0, v[2]) if v[0] == "o" else (3, self.classes.id(v[1]), v[2], v[3])

    def _begin(self):
        at, ident = lambda array: array.ctypes.data, self.classes.id
        chunks = self.code.chunks
        table, self._registers = _callbacks(self.classes)
        quiet = _longs(sorted(self.code.noreturn), np.uint64)
        columns = _longs([b for b, _ in chunks], np.uint64), _longs([at(w) for _, w in chunks], np.uint64), _longs([len(w) for _, w in chunks])
        self._ask = self._asks(), table, chunks
        self.handle = handle = LIB.flow_new(ctypes.byref(self._ask[0]), *map(at, columns), len(chunks), at(quiet), len(quiet), at(table), ident("OSMetaClass"))
        self._mark(0, self.entries)
        for which, marked in ((1, self.unknown_in), (2, self.addr_taken), (3, self.registered)):
            self._mark(which, marked)
        seeds = [(f, args) for f in sorted(self.seeds) for args in self.seeds[f]]
        f, rows = _longs([f for f, _ in seeds], np.uint64), _longs([[self._row(v) for v in args] for _, args in seeds])
        LIB.flow_seeds(handle, at(f), at(rows), len(seeds))
        pins = [(f, r, self._row(v)) for f in sorted(self.pinned) for r, v in self.pinned[f].items() if self.code.contains(f)]
        f, r, rows = _longs([x[0] for x in pins], np.uint64), _longs([x[1] for x in pins]), _longs([x[2] for x in pins])
        LIB.flow_pins(handle, at(f), at(r), at(rows), len(pins))
        for which, types in enumerate((PORT.LOAD_SEEDS, PORT.CALL_SEEDS, self.load_pins, self.ret_pins, self.pinned_ret)):
            keys, classes = _longs(list(types), np.uint64), _longs([ident(c) for c in types.values()])
            LIB.flow_types(handle, which, None, at(keys), at(classes), len(keys))
        owners, keys, classes = (_longs(x) for x in ([ident(c) for c, _ in PORT.FIELD_SEEDS], [o for _, o in PORT.FIELD_SEEDS], [ident(c) for c in PORT.FIELD_SEEDS.values()]))
        LIB.flow_types(handle, 5, at(owners), at(keys), at(classes), len(keys))
        for name in PORT.STRUCT_TYPES:
            LIB.flow_sticky(handle, ident(name))
        ptmf = _longs(sorted(self.ptmf), np.uint64)
        LIB.flow_ptmf(handle, at(ptmf), len(ptmf))
        for which, lists in ((0, self.vimpls), (1, {(None, f): sorted(offsets) for f, offsets in self.newslot.items()})):
            first = np.cumsum([0, *map(len, lists.values())], dtype=np.int64)
            columns = _longs([ident(c) if c else 0 for c, _ in lists]), _longs([k for _, k in lists], np.uint64), first, _longs([x for row in lists.values() for x in row], np.uint64)
            LIB.flow_lists(handle, which, *map(at, columns), len(lists))

    def _mark(self, which, functions):
        f = _longs(list(functions), np.uint64)
        LIB.flow_mark(self.handle, which, f.ctypes.data, len(f))

    def solve(self):
        self._begin()
        LIB.flow_solve(self.handle, ROUNDS)
        self._check()

    def run(self, f):
        """分析完再补跑一个函数。"""
        self._mark(0, [f] if f in self.entries else [])
        LIB.flow_run(self.handle, f)
        self._check()

    def _check(self):
        if self._failed:
            raise self._failed

    def covered(self, a):
        """这条指令分析到了没有。"""
        return LIB.flow_covered(self.handle, a)

    def this(self, f):
        """函数入口的 x0。"""
        return self.values()[LIB.flow_this(self.handle, f)]

    # ---- 结果：头一次用到时取出来
    def values(self):
        """编号 → 抽象值。"""
        n, had = LIB.flow_values(self.handle, 0, None), len(self._values)
        if n > had:
            rows = np.empty((n - had, 6), np.int64)
            LIB.flow_values(self.handle, had, rows.ctypes.data)
            names, out = self.classes.names, self._values
            for kind, conf, cls, lo, hi, b in rows.tolist():
                a, cls = hi << 64 | lo & (1 << 64) - 1, names[cls] if cls >= 0 else None
                out.append(None if kind == 0 else BOT if kind == 1 else
                           ("o", cls, conf) if kind == 2 else ("v", cls, conf, a) if kind == 3 else ("f", cls, a, conf, b & MASK if b != -1 else None) if kind == 4 else
                           ("i", cls, a, conf) if kind == 5 else ("x", cls, conf) if kind == 6 else ("y", cls, a, conf) if kind == 7 else
                           ("c", a) if kind == 8 else ("s", a) if kind == 9 else ("p", a if a >= 0 else None, "obj" if b else "unk") if kind == 10 else
                           ("n", a) if kind == 11 else ("a", a if a >= 0 else None, self._source(b)) if kind == 12 else ("e", (a, b)) if kind == 13 else
                           ("q", out[b], a) if kind == 14 else ())
        return self._values

    def _source(self, b):
        return "ret:" + self._texts[b - 64] if b >= 64 else f"arg{b - 7}" if b >= 7 else _SOURCES[b]

    def records(self, name):
        """flow.c 记下的一张表，每行一条。"""
        n = c_int64()
        at = LIB.flow_records(self.handle, list(SITES).index(name), ctypes.byref(n))
        return np.frombuffer(ctypes.string_at(at, 8 * SITES[name] * n.value), np.int64).reshape(-1, SITES[name]) if n.value else np.empty((0, SITES[name]), np.int64)

    def accesses(self):
        """([(来历不明?, 类的编号或指针的编号, 偏移, 宽度, 函数, 指令)], {经它虚调用过的来历不明的指针})，每次按对象访问内存一条。"""
        n, calls = len(self.records("bases")), c_int64()
        rows, called = np.empty((2 * n, 6), np.int64), np.empty(n, np.int64)
        rows = rows[:LIB.flow_accesses(self.handle, rows.ctypes.data, called.ctypes.data, ctypes.byref(calls))]
        return rows, set(called[:calls.value].tolist())

    def _grouped(self, name, make, box=list):
        out = defaultdict(box)
        add = box.append if box is list else box.add
        for row in self.records(name).tolist():
            add(out[row[0] & MASK], make(row))
        return out

    @cached_property
    def slot_sites(self):
        """ldr 地址 → [(类, 槽偏移, 把握)]"""
        names = [*self.classes.names, None]
        return self._grouped("slot_sites", lambda r: (names[r[1]], r[2], r[3]))

    @cached_property
    def field_sites(self):
        """指令地址 → [(类, 12 偏移(指令立即数), 访问宽度/种类, 基址值种类, 把握)]"""
        names = self.classes.names
        return self._grouped("field_sites", lambda r: (names[r[1]], r[2], "add" if r[3] < 0 else r[3], "o" if r[4] == 2 else "x", r[5]))

    @cached_property
    def field_spans(self):
        """经成员指针的访问：地址 → [(类, 成员偏移, 有效偏移)]"""
        names = self.classes.names
        return self._grouped("field_spans", lambda r: (names[r[1]], r[2] & MASK, (r[2] & MASK) + r[3]))

    @cached_property
    def reg_uses(self):
        """同下，不论 xN 是不是常量：地址 → {(类, 寄存器, 把握)}"""
        names = self.classes.names
        return self._grouped("reg_uses", lambda r: (names[r[1]], r[2], r[3]), set)

    @cached_property
    def reg_sites(self):
        """寄存器偏移访问 [对象, xN] / add xD,对象,xN 且 xN 是常量：地址 → {(类, 常量, 常量寄存器, 把握)}"""
        names = self.classes.names
        return self._grouped("reg_sites", lambda r: (names[r[1]], r[3] << 64 | r[2] & MASK, r[4], r[5]), set)

    @cached_property
    def bases(self):
        """指令地址 → 基址寄存器的抽象值（诊断与范围先验用）"""
        values = self.values()
        return self._grouped("bases", lambda r: values[r[1]], set)

    @cached_property
    def ptmf_this(self):
        """调 _ptmf2ptf 的 bl 地址 → 参数 0（虚槽按这个对象的虚表算）"""
        values = self.values()
        return self._grouped("ptmf_this", lambda r: values[r[1]], set)

    @cached_property
    def calls(self):
        """ldr 地址 → blr/br 地址"""
        return {ldr & MASK: pc & MASK for ldr, pc in self.records("calls").tolist()}

    @cached_property
    def indirect(self):
        """[(blr 地址, 取指针的 ldr 地址或 None, 基址种类)]"""
        return [(pc & MASK, ldr & MASK if ldr != -1 else None, ("unk", "obj", "const", "a")[kind]) for pc, ldr, kind in self.records("indirect").tolist()]

    @cached_property
    def unknown_src(self):
        """接收者不明的取槽 ldr → 对象指针的来源（argN/ret/field/deref/load/none/merge）"""
        return {pc & MASK: self._source(b) for pc, b in self.records("unknown_src").tolist()}

    @cached_property
    def nsrc(self):
        """调用地址 → 返回类型不明的调用是谁（诊断：补 FACTORY/VGETTER 用）"""
        return {pc & MASK: self._texts[text] for pc, text in self.records("nsrc").tolist()}

    @cached_property
    def reached(self):
        """分析到了的指令地址。"""
        out = np.empty(sum(len(w) for _, w in self.code.chunks), np.uint64)
        return set(out[:LIB.flow_reach(self.handle, out.ctypes.data)].tolist())
