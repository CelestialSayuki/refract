"""A7 kext 代码里数据引用的 12→13 对应（maps/pairs.json 只管 bl 目标，这里管 adrp+add/ldr 引用的数据对象）。

一、引用提取（refs）
  adrp 后（可隔最多两条 nop）紧跟以同一寄存器为基址的 add / ldr / str（ldr q 按 16 字节缩放）；另外收 adr 与 ldr 字面量
  （12 的合并式内核把一部分 adrp 对优化成了这两种：AGXG3 有 7 个 adr、20 个 ldr 字面量指向 __DATA.__data，
  merged_kc.references 漏掉了它们）。种类：add（取地址）/ ld8（ldr x，8 字节整数装载）/ ld（其它装载）/ st。
  13 里 kext 对外部数据走 GOT：adrp; ldr x,[__got 槽]，槽里是直接 VA；解引用后当作引用的地址（种类 got），
  __stubs 里的桩不算。13 的虚表 adrp+add 取槽 0（头 +0x10），归一到 0,0 头；12 用 add #0x10 两步，本来就是头。

二、归属（owner）
  12 的数据段（__TEXT.__const/__cstring/__os_log、__DATA_CONST.__const、__DATA.__data/__common/__bss 等）里，
  内核自己的对象在前，kext 的对象按 ModuleIndex 依次排在后面。对每个节：
  1. 收全体代码（内核本体 = __TEXT_EXEC 第一个桩头之前 + __KLD；kext = 各桩头后的代码）的引用，每个地址有一组引用者；
  2. 引用者按 内核=0、kext=ModuleIndex+1 编号，在按地址排好的 (地址, 引用者) 上求最长不降子列（每个地址至多选一个
     引用者），选中的就是归属（how=lis）；
  3. 没选中的：落在某个模块选中地址的 [最小, 最大] 区间里就归它（interval，常见于"内核对象只被 kext 引用"）；
     落在两个模块之间的空隙，引用者里恰有其中一个就归它（gap），否则 unknown。
  未被任何代码引用的地址只按区间判。字符串池去重后不守这个顺序（见 CLI 的 lis 比例），字符串反正按值复制。

三、A7 引用的分类（classify，按"同一 kext 里这个地址被怎样访问"判）
  self 自己的 / a7 别的 A7 独有 kext 的（一起搬）/ dso 12 内核 Mach-O 头 0xfffffff007004000（合并式里所有 kext 的
  __dso_handle 都指向它，os_log 用；13 里各指自己的头，换成新 kext 的头，不能对应到固定地址）/ str 字符串（按值复制）/
  literal 别人 __TEXT.__const 里只被 ldr s/d/q 装载的（合并时 literal4/8/16 池被去重放到了第一个用户的区里，
  所以 LIS 会把它归到内核或 M2Scaler 这类无关 kext；按值复制，字节数 = 装载宽度，见 literals()）/
  got 只被 ldr x 读的别人的 __DATA_CONST 指针槽（见五）/ code 别人的函数地址（查 pairs.json）/
  kernel、shared（13 里有同名 kext）、unknown：要对应的数据对象。

四、对应（build）
  锚点：
  - meta：12 的元类对象 → 13 的 `__ZN<长度><类名>10gMetaClassE`（内核导出）或 13 kext 里同名类的元类对象。两边都由
    _ctor_scan 从 OSMetaClass 构造调用的 x0/x1 反推（回看 16 条，遇调用/函数边界清空寄存器，同名多处的丢掉）。
    注意 family.metaclasses12 不清寄存器：外置的 `C::MetaClass::MetaClass()` 里 x0 = this，它会拿上一个函数残留的
    adrp 当元类对象（13 上同样写法曾让 971 个类名各出两个地址），CLI 第一行报告两者差异。
  - metaptr：12 __DATA_CONST 里唯一装着某元类对象的 8 字节槽（`类::metaClass` 指针变量）→ 13 的 `__ZN…9metaClassE`。
  - vtmeta：虚表前 16 槽里第一个 `adrp x0; add x0,x0; ret`（getMetaClass）返回的元类对象给出类名 → 13 的 `__ZTV<类名>`
    或 13 里 getMetaClass 返回同名元类的虚表；同名多个虚表时留与元类对象同归属的；两边槽数差太多的不收。
    （由此确认 12 的 IOService 虚表是 0xfffffff0073de430，167 槽；specs._io_base 用的 0xfffffff0073ea5e8 是 IORTC 的。）
  - 函数地址用 pairs.json（harvest + vharvest）当已知对应；两边的 Mach-O 头（dso）互为相等记号。
  同位置投票（仿 harvest）：
  - 共有 kext（12 与 13 都有代码）：整个 kext 的数据引用序列按代码顺序排，字符串按内容、已知对应按 13 地址作为相等记号，
    difflib 对齐后等长替换区间逐位记票 12 地址 → 13 地址；
  - pairs.json 里两边都在内核本体的函数对：函数体（到下一个 bl 目标/符号为止，最多 0x2000 字节）的引用序列同样对齐记票。
  - 函数地址不进序列：12 合并时把近处的 adrp+add 优化成 adr（且只收本段外的），13 仍是 adrp+add，留着会让等长块错位。
  - 12 的 ld8 落在虚表里（-fapple-kext 的 super::f() 经父类虚表槽调用）归一成虚表头，13 的 GOT 指向虚表同样归一，
    两边一一对位，投出来的是 12 虚表头 → 13 虚表头。
  - 12 的 ld8 读 __DATA_CONST 的指针槽：可能是合并时留下的真 GOT 槽（13 对应的是槽里的目标），也可能是
    `kOSBooleanTrue`、`类::metaClass` 这种 const 指针变量（13 对应的是变量本身），槽与目标各记一票，由节种类筛掉错的那个。
  收票条件：票 ≥ 2，最高票 ≥ 次高票的 2 倍，13 目标没被别人占，节的种类相同（__TEXT 常量 / __DATA_CONST / 可写数据），
  归属相容（12 内核对象 → 13 内核；12 共有 kext X 的对象 → 13 的 X；12 unknown 不限）。例外：12 可写 → 13 __DATA_CONST
  在直接票 ≥ 3 且一边倒、13 目标是导出符号时放行（13 把 kernel_task 等改成 SECURITY_READ_ONLY_LATE 挪进了 __DATA_CONST）。
  把握：锚点、或票 ≥ 3 且 ≥ 次高票 3 倍为"高"，其余"中"。迭代 4 轮（新收的对应变成相等记号，再对一遍）。
  每轮之后两条结构规则（来源分别记 delta、ptrval）：
  - delta：只有 1 票、无对立票的候选，同节 ±0x80 内有 ≥ 2 个已对应或候选邻居的 13−12 偏移差与它相同，收为"中"
    （同一组全局变量两边相对布局不变，如 AppleARMPlatform 的 0xfffffff0088e7770… 九个连续槽）。
  - ptrval：12 指针常量已对应到 13 指针常量，则 12 槽里的目标 → 13 常量里的值（静态指针，直接读）。
  最后 delta0：A7 目标里一票都没有的，同节 ±0x40 上下最近的已对应邻居偏移差相同，或只有一侧但 12 归属内核且 13 落点
  正好是导出符号，收为"中"（page_size/page_mask/page_shift 这种）。
  其余只有 1 票的不收，CLI 里作为候选列出（另列"被占"的票，看冲突）。

五、GOT 式槽（got_slots）
  12 的 A7 kext 用 adrp; ldr x 读 __DATA_CONST 里别人（内核/共有 kext）的 8 字节指针槽。实测多数是父类虚表的槽
  （super::start 读的 0xfffffff0073de6e8 是 IOService 虚表的槽 85 = IOService::start，不是独立的"指针表"），其余是
  const 指针变量（kOSBooleanTrue/False 等）和 `类::metaClass`。__DATA_CONST 只读，读出来就是链接时的常量，
  所以槽本身不用对应：引擎给新 kext 开 __got 槽，装"槽里目标"的 13 对应。build 顺带给出（json 的 got13）：
  - vtable：槽在虚表里且虚表头已对应 → vslots.slot_map 把下标映到 13 虚表再读槽。先去掉 13 在 OSObject 层新增的
    `Dispatch(IORPC)` 槽（有内核符号名）再对齐；对不上的按上下邻居的位移推（两侧一致才收），否则按骨架相似度挑
    （vtable~sim，把握低）。虚表途径优先于 pairs.json：12 父类没覆盖、13 覆盖了的虚函数（CLI 里那条"不一致"），
    super::f() 在 13 应落到覆盖版。
  - pairs：目标是函数且 pairs.json 有；datamap：目标是数据且本表有。

限制（未验证的地方）：
  - 只能对应"被共有 kext 或已配对的内核函数在同位置引用过"的对象；13 的内核里只有导出的数据才能被 kext 经 GOT 引用，
    12 的内核私有对象在 13 里可能根本没有导出名。
  - 投票不看对象大小与内容；节种类与归属的相容检查是唯一的类型约束。delta/delta0 只靠布局，没有名字可核。
  - 12 的 adrp 与使用者之间隔了别的指令（非 nop）的约 0.2% 不收（两边同规则）。
  - 归属的最长不降子列假设"节内按 ModuleIndex 单调"。
  - 字面量的字节数取装载宽度；`ldr q` 读 16 字节之外的相邻部分（按偏移读的大表）不会自动并入，要看 literals() 的连号。
"""
import bisect
import json
import struct
from collections import Counter, defaultdict

import numpy as np

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.calls import branch_sites
from patches.lib.epitaxy.classes.family import metaclasses12
from patches.lib.epitaxy.classes.harvest import OUT as PAIRS
from patches.lib.epitaxy.classes.images import K12, K13
from patches.lib.epitaxy.classes.inventory import missing_kexts
from patches.lib.epitaxy.classes.vslots import scan_vtables
from patches.lib.epitaxy.native import SequenceMatcher
from patches.lib.kernel.merged_kc import va_of

PORT = port.current()

OUTPUT = PORT.derived / "datamap.json"
KERNEL, UNKNOWN = "kernel", "unknown"
NOP = 0xD503201F
ADD, LD8, LD, ST = "add", "ld8", "ld", "st"
DSO = "dso"                                                       # 引用的是 Mach-O 头（__dso_handle，os_log 用）
_KINDS = (ADD, LD8, LD, ST)


# ---------------------------------------------------------------- 引用提取

def refs(base, raw):
    """一段代码里解出的绝对地址：[(引用点, 地址, 种类)]，按引用点排序。adr/ldr 字面量只收落在这段代码之外的。"""
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4").astype(np.int64)
    n = len(w)
    if n < 2:
        return []
    page0, off0 = base & ~0xfff, base & 0xfff
    sites, rel, kinds = [], [], []

    idx = np.nonzero((w[:-1] & 0x9f000000) == 0x90000000)[0]
    j = idx + 1
    for _ in range(2):                                            # adrp 与使用者之间的 nop（链接器把 add 优化掉）
        j = np.where((j < n - 1) & (w[np.minimum(j, n - 1)] == NOP), j + 1, j)
    first, second = w[idx], w[np.minimum(j, n - 1)]
    imm = ((first >> 29) & 3) | (((first >> 5) & 0x7ffff) << 2)
    imm = np.where(imm & 0x100000, imm - 0x200000, imm)
    page = ((off0 + idx * 4) & ~0xfff) + (imm << 12)
    is_add = (second & 0xffc00000) == 0x91000000
    is_ls = (second & 0x3b000000) == 0x39000000
    ok = (j < n) & (((second >> 5) & 31) == (first & 31)) & (is_add | is_ls)
    size, vec, opc = (second >> 30) & 3, (second >> 26) & 1, (second >> 22) & 3
    scale = np.where((vec == 1) & ((opc & 2) != 0), 4, size)
    lo = np.where(is_add, (second >> 10) & 0xfff, ((second >> 10) & 0xfff) << scale)
    load = np.where(vec == 1, (opc & 1) != 0, opc != 0)
    kind = np.where(is_add, 0, np.where(load, np.where((vec == 0) & (size == 3) & (opc == 1), 1, 2), 3))
    sites.append(idx[ok] * 4)
    rel.append(page[ok] + lo[ok] - off0)                          # 相对 base
    kinds.append(kind[ok])

    i = np.nonzero((w & 0x9f000000) == 0x10000000)[0]             # adr
    x = w[i]
    imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
    imm = np.where(imm & 0x100000, imm - 0x200000, imm)
    t = i * 4 + imm
    keep = (t < 0) | (t >= n * 4)
    sites.append(i[keep] * 4), rel.append(t[keep]), kinds.append(np.zeros(int(keep.sum()), dtype=np.int64))

    lit_int = ((w & 0xbf000000) == 0x18000000) | ((w & 0xff000000) == 0x98000000)
    lit_vec = (w & 0x3f000000) == 0x1c000000
    i = np.nonzero(lit_int | lit_vec)[0]                          # ldr 字面量
    x = w[i]
    imm = (x >> 5) & 0x7ffff
    imm = np.where(imm & 0x40000, imm - 0x80000, imm)
    t = i * 4 + imm * 4
    keep = (t < 0) | (t >= n * 4)
    k = np.where(((x & 0xff000000) == 0x58000000), 1, 2)          # ldr x 字面量算 ld8
    sites.append(i[keep] * 4), rel.append(t[keep]), kinds.append(k[keep])

    s = np.concatenate(sites)
    r = np.concatenate(rel)
    k = np.concatenate(kinds)
    order = np.argsort(s, kind="stable")
    return [(base + int(a), (base + int(b)) & 0xffffffffffffffff, _KINDS[int(c)])
            for a, b, c in zip(s[order], r[order], k[order])]


# ---------------------------------------------------------------- 段/节

CONTAINERS = {"__PRELINK_TEXT", "__PLK_TEXT_EXEC", "__PRELINK_DATA", "__PLK_DATA_CONST", "__PRELINK_INFO",
              "__PLK_LLVM_COV", "__PLK_LINKEDIT", "__LINKEDIT"}


def _section_table(kernel, extra=()):
    """[(起点, 终点, 段, 节)] 按起点排序；extra 追加 13 kext 自己的段。13 装 kext 的容器段不收（与 kext 的节重叠）。"""
    rows = []
    for seg in [s for s in kernel.segs if s["name"] not in CONTAINERS] + list(extra):
        for sec in seg["sections"]:
            if sec["size"]:
                rows.append((sec["addr"], sec["addr"] + sec["size"], seg["name"], sec["name"]))
    rows.sort()
    return rows


def _lookup(table, starts, address):
    i = bisect.bisect_right(starts, address) - 1
    if i >= 0 and table[i][0] <= address < table[i][1]:
        return table[i]
    return None


def kind_of(seg, sect):
    """节的种类：str / tconst / dconst / got / rw / code / other。"""
    if sect in ("__cstring", "__os_log"):
        return "str"
    if seg in ("__TEXT_EXEC", "__PLK_TEXT_EXEC", "__KLD") and sect in ("__text", "__stubs", "initcode"):
        return "code"
    if seg == "__TEXT" and sect == "__const":
        return "tconst"
    if sect == "__got":
        return "got"
    if seg in ("__DATA_CONST", "__PLK_DATA_CONST") and sect == "__const":
        return "dconst"
    if seg in ("__DATA", "__PRELINK_DATA") and sect in ("__data", "__common", "__bss", "__sysctl_set"):
        return "rw"
    return "other"


def _cstr(kernel, address):
    for size in (512, 128, 32, 8):
        try:
            raw = kernel.read(address, size)
            break
        except ValueError:
            continue
    else:
        return None
    end = raw.find(b"\0")
    return raw[:end] if end >= 0 else raw


class Spans:
    """虚表区间：{头: 槽数} → 查一个地址落在哪个虚表（头 ≤ a < 头 + 0x10 + 8n）。"""

    def __init__(self, tables):
        self.tables = tables
        self.heads = sorted(tables)
        self.ends = [h + 16 + 8 * tables[h] for h in self.heads]

    def count(self, head):
        return self.tables.get(head)

    def head(self, address):
        i = bisect.bisect_right(self.heads, address) - 1
        return self.heads[i] if i >= 0 and address < self.ends[i] else None


# ---------------------------------------------------------------- 12 视图与归属

def _slot12(s12, address):
    """12 __DATA_CONST 里一个 8 字节槽若装着链式指针（解出来落在 12 的某个节里），返回目标，否则 None。"""
    if s12.section(address)[0] != "__DATA_CONST":
        return None
    value = struct.unpack("<Q", s12.k12.kernel.read(address, 8))[0]
    if not value or not (value >> 36) or (value & 0xfffffffff) < 0x004000000:
        return None
    target = va_of(value)
    return target if s12.section(target)[0] else None


class Side12:
    def __init__(self, k12):
        self.k12 = k12
        kernel = k12.kernel
        self.table = _section_table(kernel)
        self.starts = [r[0] for r in self.table]
        stubs = [s for s in k12.kc.stubs]
        text = next(s for s in kernel.segs if s["name"] == "__TEXT_EXEC")
        first = text["vm"] + stubs[0].offset - text["fo"]
        self.kernel_chunks = [(text["vm"], kernel.read(text["vm"], first - text["vm"]))]
        kld = next((x for s in kernel.segs if s["name"] == "__KLD" for x in s["sections"] if x["name"] == "__text"), None)
        if kld:
            self.kernel_chunks.append((kld["addr"], kernel.read(kld["addr"], kld["size"])))
        self.bundle_of = {e["ModuleIndex"]: b for b, e in k12.kexts.items() if "ModuleIndex" in e}
        self.code_range = {}                                      # bundle → (起点, 终点)
        for b in k12.kexts:
            st = k12.stub(b)
            if st and st.size:
                self.code_range[b] = (st.code, st.end)
        self.vt = Spans(scan_vtables(k12, "__DATA_CONST"))
        self.header = next(s["vm"] for s in kernel.segs if s["name"] == "__TEXT")        # 合并式里所有 kext 的 __dso_handle
        self._refs = None
        self._owners = None

    def section(self, address):
        row = _lookup(self.table, self.starts, address)
        return (row[2], row[3]) if row else (None, None)

    def kind(self, address):
        seg, sect = self.section(address)
        return kind_of(seg, sect) if seg else "other"

    def code_owner(self, address):
        for b, (lo, hi) in self.code_range.items():
            if lo <= address < hi:
                return b
        text = self.kernel_chunks[0]
        return KERNEL if text[0] <= address < text[0] + len(text[1]) else None

    def module_refs(self):
        """{模块: [(引用点, 地址, 种类)]}，模块 = kernel 或 bundle。"""
        if self._refs is None:
            out = {KERNEL: [r for base, raw in self.kernel_chunks for r in refs(base, raw)]}
            for b in sorted(self.code_range, key=lambda b: self.k12.kexts[b]["ModuleIndex"]):
                out[b] = [r for base, raw in self.k12.code(b) for r in refs(base, raw)]
            self._refs = out
        return self._refs

    def rank(self, module):
        return 0 if module == KERNEL else self.k12.kexts[module]["ModuleIndex"] + 1

    def module(self, rank):
        return KERNEL if rank == 0 else self.bundle_of[rank - 1]

    def owners(self):
        """{地址: (归属, how)}，以及每节的 lis 统计与区间（供未被引用的地址查）。"""
        if self._owners is not None:
            return self._owners
        referrers, counts = defaultdict(set), Counter()
        for module, rows in self.module_refs().items():
            r = self.rank(module)
            for site, address, kind in rows:
                if self.section(address)[0] in (None, "__TEXT_EXEC", "__KLD"):
                    continue
                referrers[address].add(r)
                counts[address] += 1
        by_section = defaultdict(list)
        for address in referrers:
            by_section[self.section(address)].append(address)
        table, stats, intervals = {}, {}, {}
        for sec, addresses in by_section.items():
            addresses.sort()
            chosen = _lis(addresses, referrers)
            spans = {}
            for a, r in chosen.items():
                lo, hi = spans.get(r, (a, a))
                spans[r] = (min(lo, a), max(hi, a))
            order = sorted(spans.items(), key=lambda kv: kv[1][0])
            los = [v[0] for _, v in order]
            for a in addresses:
                if a in chosen:
                    table[a] = (self.module(chosen[a]), "lis")
                    continue
                i = bisect.bisect_right(los, a) - 1
                if i >= 0 and a <= order[i][1][1]:
                    table[a] = (self.module(order[i][0]), "interval")
                    continue
                near = {order[i][0]} if i >= 0 else set()
                if i + 1 < len(order):
                    near.add(order[i + 1][0])
                hit = near & referrers[a]
                table[a] = (self.module(hit.pop()), "gap") if len(hit) == 1 else (UNKNOWN, "gap")
            stats[sec] = (len(chosen), len(addresses))
            intervals[sec] = (los, order)
        self._owners = dict(table=table, stats=stats, intervals=intervals, referrers=referrers, counts=counts)
        return self._owners

    def owner(self, address):
        o = self.owners()
        if address in o["table"]:
            return o["table"][address][0]
        sec = self.section(address)
        if sec[0] is None:
            return UNKNOWN
        if sec[0] == "__TEXT_EXEC":
            return self.code_owner(address) or UNKNOWN
        los, order = o["intervals"].get(sec, ([], []))
        i = bisect.bisect_right(los, address) - 1
        if i >= 0 and address <= order[i][1][1]:
            return self.module(order[i][0])
        return UNKNOWN


def _lis(addresses, referrers):
    """按地址升序、每个地址至多选一个引用者的最长不降子列（引用者编号）。同一地址的候选按编号降序处理，保证至多选一个。"""
    tails, tail_at, prev, elems = [], [], [], []
    for a in addresses:
        for r in sorted(referrers[a], reverse=True):
            k = bisect.bisect_right(tails, r)
            e = len(elems)
            elems.append((a, r))
            prev.append(tail_at[k - 1] if k else -1)
            if k == len(tails):
                tails.append(r)
                tail_at.append(e)
            else:
                tails[k], tail_at[k] = r, e
    chosen = {}
    e = tail_at[-1] if tail_at else -1
    while e >= 0:
        a, r = elems[e]
        chosen[a] = r
        e = prev[e]
    return chosen


# ---------------------------------------------------------------- 13 视图

class Side13:
    def __init__(self, k13):
        self.k13 = k13
        kernel = k13.kernel
        extra, self.got, self.stubs, self.claims = [], [], [], []
        self.headers = {next(s["vm"] for s in kernel.segs if s["name"] == "__TEXT")}      # Mach-O 头（__dso_handle）
        for b, info in k13.kexts.items():
            if "_PrelinkExecutableLoadAddr" not in info or "_PrelinkInterfaceUUID" in info:
                continue
            self.headers.add(info["_PrelinkExecutableLoadAddr"])
            for seg in kernel.ksegments(b):
                extra.append(seg)
                if seg["vs"]:
                    self.claims.append((seg["vm"], seg["vm"] + seg["vs"], b))
                for sec in seg["sections"]:
                    if sec["name"] == "__got":
                        self.got.append((sec["addr"], sec["addr"] + sec["size"]))
                    elif sec["name"] == "__stubs":
                        self.stubs.append((sec["addr"], sec["addr"] + sec["size"]))
        self.table = _section_table(kernel, extra)
        self.starts = [r[0] for r in self.table]
        self.claims.sort()
        self.claim_starts = [c[0] for c in self.claims]
        self.got.sort()
        self.stubs.sort()
        tables = scan_vtables(k13, "__DATA_CONST")
        tables.update(scan_vtables(k13, "__PLK_DATA_CONST"))
        self.vt = Spans(tables)
        self.names = k13.names()
        self.sorted_names = sorted(self.names)

    def section(self, address):
        row = _lookup(self.table, self.starts, address)
        return (row[2], row[3]) if row else (None, None)

    def kind(self, address):
        seg, sect = self.section(address)
        return kind_of(seg, sect) if seg else "other"

    def owner(self, address):
        i = bisect.bisect_right(self.claim_starts, address) - 1
        if i >= 0 and address < self.claims[i][1]:
            return self.claims[i][2]
        return KERNEL if self.section(address)[0] else UNKNOWN

    @staticmethod
    def _inside(ranges, address):
        i = bisect.bisect_right(ranges, (address, float("inf"))) - 1
        return i >= 0 and ranges[i][0] <= address < ranges[i][1]

    def resolve(self, site, address, kind):
        """GOT 槽解引用、虚表槽 0 归一到头；桩里的引用返回 None。"""
        if self._inside(self.stubs, site):
            return None
        if kind == LD8 and self._inside(self.got, address):
            address, kind = va_of(struct.unpack("<Q", self.k13.kernel.read(address, 8))[0]), "got"
        if address in self.headers:
            return address, DSO
        head = self.vt.head(address)
        if head is not None and address in (head, head + 16):
            address = head
        return address, kind

    def name(self, address):
        if address in self.names:
            return self.names[address]
        i = bisect.bisect_right(self.sorted_names, address) - 1
        if i >= 0:
            base = self.sorted_names[i]
            if address - base < 0x400 and self.section(base) == self.section(address):
                return f"{self.names[base]}+{address - base:#x}"
        return None


def _ctor_scan(kernel, chunks, ctor, stub=None):
    """OSMetaClass 构造调用的 (x0 元类对象, x1 类名)：{类名: {x0…}}。回看 16 条，遇到调用/函数边界清空寄存器，
    mov/ldr 覆盖的作废（外置的 `C::MetaClass::MetaClass()` 里 x0 = this，不清空会拿到上一个函数残留的 adrp）。"""
    found = defaultdict(set)
    for code in chunks:
        for base, raw in code:
            w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
            for site, target, kind in branch_sites(raw, base):
                if kind != "bl":
                    continue
                real = stub(target, code) if stub else None
                if (real if real is not None else target) != ctor:
                    continue
                index, regs = (site - base) // 4, {}
                for k in range(max(0, index - 16), index):
                    x = int(w[k])
                    if (x & 0xfc000000) in (0x94000000, 0x14000000) or x == 0xD65F03C0 or \
                            (x & 0xfffffc1f) == 0xD61F0000:
                        regs.clear()
                    elif (x & 0x7fe0ffe0) == 0x2a0003e0 or ((x & 0x3b000000) == 0x39000000 and (x >> 22) & 3):
                        regs.pop(x & 31, None)
                    elif (x & 0x9f000000) == 0x90000000:
                        imm = ((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2)
                        if imm & 0x100000:
                            imm -= 0x200000
                        regs[x & 31] = ((base + k * 4) & ~0xfff) + (imm << 12)
                    elif (x & 0xffc00000) == 0x91000000:
                        if ((x >> 5) & 31) in regs:
                            regs[x & 31] = regs[(x >> 5) & 31] + ((x >> 10) & 0xfff)
                        else:
                            regs.pop(x & 31, None)
                if 0 in regs and 1 in regs:
                    name = _cstr(kernel, regs[1])
                    if name:
                        found[name.decode("latin1")].add(regs[0])
    return found


def metaclasses12_strict(k12):
    """{12 元类对象地址: 类名}：同 family.metaclasses12，但寄存器跟踪按 _ctor_scan 的规则，同名多处的不要。"""
    found = _ctor_scan(k12.kernel, [[k12.kernel_text()]], PORT.CTOR12)
    return {next(iter(a)): n for n, a in found.items() if len(a) == 1}


def metaclasses13(k13):
    """{类名: 13 元类对象地址}：内核导出符号 + 13 全部代码里 OSMetaClass 构造调用的 x0/x1（_ctor_scan）。"""
    chunks = [[k13.kernel_text()]] + [k13.code(b) for b in k13.kexts]
    found = _ctor_scan(k13.kernel, chunks, PORT.CTOR13, k13.stub_target)
    out = {n: next(iter(a)) for n, a in found.items() if len(a) == 1}
    checked = wrong = 0
    for name, address in k13.symbols.items():                     # 导出符号优先；顺便核对扫描的准确率
        if name.startswith("__ZN") and name.endswith("10gMetaClassE"):
            cls = _unmangle_class(name[4:-len("10gMetaClassE")])
            if cls:
                if cls in out:
                    checked += 1
                    wrong += out[cls] != address
                out[cls] = address
    _STATE["meta13_check"] = (checked, wrong, sum(1 for a in found.values() if len(a) > 1))
    return out


def _unmangle_class(text):
    """`9IOService` → IOService；嵌套名（`N…E`）不认。"""
    i = 0
    while i < len(text) and text[i].isdigit():
        i += 1
    if not i or int(text[:i]) != len(text) - i:
        return None
    return text[i:]


def _meta_symbol(name, suffix="10gMetaClassE"):
    return f"__ZN{len(name)}{name}{suffix}"


# ---------------------------------------------------------------- 投票

def _func_pairs():
    if not PAIRS.exists():
        return {}
    return {int(a, 16): int(v[0], 16) for a, v in json.loads(PAIRS.read_text()).items()}


class Matcher:
    def __init__(self, s12, s13, known, funcs):
        self.s12, self.s13 = s12, s13
        self.known = dict(known)                                  # 12 数据 → 13 数据
        self.source = {a: "anchor" for a in known}
        self.funcs = funcs                                        # 12 函数 → 13 函数
        self.votes = defaultdict(Counter)
        self.blocked = defaultdict(Counter)                       # 目标已被别人占的票（只给 CLI 看冲突）
        self.votes_seen = Counter()                               # 各 12 地址累计收到过的票（含被占的）
        self._str12, self._str13 = {}, {}

    def _s(self, cache, kernel, address):
        if address not in cache:
            cache[address] = _cstr(kernel, address)
        return cache[address]

    def items12(self, rows):
        """12 的引用 → [(归一后的地址, 种类, 备选)]。ld8 落在虚表里的归一到虚表头；ld8 读 __DATA_CONST 别的指针槽时，
        备选 = 槽里的目标（12 里真 GOT 槽 → 13 对应的是目标；`类::metaClass` 这种指针变量 → 13 对应的是变量本身，两种都记票）。"""
        out = []
        for site, address, kind in rows:
            if address == self.s12.header:
                out.append((0, DSO, None))
                continue
            k, alt = self.s12.kind(address), None
            if k == "code":
                continue                                          # 函数地址两边写法不同（12 合并时近处的 adrp+add 变成 adr），不进序列
            if k == "dconst" and kind == LD8:
                alt = _slot12(self.s12, address)                  # scan_vtables 会把真 GOT 槽连片误认成虚表，目标也记票
                head = self.s12.vt.head(address)
                if head is not None:
                    address = head
            out.append((address, k, alt))
        return out

    def items13(self, rows):
        out = []
        for site, address, kind in rows:
            r = self.s13.resolve(site, address, kind)
            if r is not None and (r[1] == DSO or self.s13.kind(r[0]) != "code"):
                out.append((r[0], DSO if r[1] == DSO else self.s13.kind(r[0])))
        return out

    def _token12(self, address, k, alt):
        if k == DSO:
            return (DSO,)
        if k == "str":
            return ("s", self._s(self._str12, self.s12.k12.kernel, address))
        for a in (address, alt):
            if a is None:
                continue
            if a in self.known:
                return self.known[a]
            if a in self.funcs:
                return self.funcs[a]
        return ("?", address)

    def tokens13(self, items):
        return [(DSO,) if k == DSO else ("s", self._s(self._str13, self.s13.k13.kernel, a)) if k == "str" else a
                for a, k in items]

    def vote(self, items12, items13, votes, votes_alt):
        t12, t13 = [self._token12(*it) for it in items12], self.tokens13(items13)
        taken = set(self.known.values())
        sm = SequenceMatcher(None, t12, t13, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "replace" or i2 - i1 != j2 - j1:
                continue
            for (x, kx, alt), (y, ky) in zip(items12[i1:i2], items13[j1:j2]):
                if kx in ("str", "code", DSO) or ky in ("str", "code", DSO):
                    continue
                if x in self.known or (alt is not None and (alt in self.known or alt in self.funcs)):
                    continue
                if y in taken:
                    self.blocked[x][y] += 1
                    self.votes_seen[x] += 1
                    if alt is not None:
                        self.blocked[alt][y] += 1
                        self.votes_seen[alt] += 1
                    continue
                votes[x][y] += 1
                self.votes_seen[x] += 1
                if alt is not None:
                    votes_alt[alt][y] += 1
                    self.votes_seen[alt] += 1

    def compatible(self, x, y, strong=False):
        """节种类相同且归属相容；12 可写 → 13 __DATA_CONST 只在强票且 13 目标是导出符号时放行
        （13 把 kernel_task 等改成 SECURITY_READ_ONLY_LATE，挪进了 __DATA_CONST）。"""
        kx, ky = self.s12.kind(x), self.s13.kind(y)
        if kx in ("str", "code", "other"):
            return False
        if kx != ky and not (strong and kx == "rw" and ky == "dconst" and y in self.s13.names):
            return False
        ox, oy = self.s12.owner(x), self.s13.owner(y)
        return ox == UNKNOWN or ox == oy

    def accept(self, votes, votes_alt):
        added, taken = 0, set(self.known.values())
        merged = defaultdict(Counter)
        for table in (votes, votes_alt):
            for x, counter in table.items():
                merged[x].update(counter)
        for x, counter in sorted(merged.items(), key=lambda kv: -sum(kv[1].values())):
            if x in self.known:
                continue
            (y, n), *rest = counter.most_common(2)
            second = rest[0][1] if rest else 0
            direct = votes.get(x, Counter())
            strong = direct[y] >= 3 and (direct.most_common(2)[1][1] if len(direct) > 1 else 0) * 3 <= direct[y]
            if n < 2 or second * 2 > n or y in taken or not self.compatible(x, y, strong):
                continue
            self.known[x] = y
            self.source[x] = ("高" if n >= 3 and second * 3 <= n else "中", n, second)
            taken.add(y)
            added += 1
        return added


    def accept_by_delta(self, votes, window=0x80, need=2):
        """只有 1 票（无对立票）的候选：12 里相邻（同节 ±window）的已对应对象或别的候选与它的 13−12 偏移差相同，
        且这样的支持者 ≥ need 个，就收（同一组全局变量/结构体在两边的相对布局不变）。"""
        taken = set(self.known.values())
        cands = {}
        for x, counter in votes.items():
            if x in self.known or len(counter) != 1:
                continue
            (y, n), = counter.items()
            if n == 1 and y not in taken and self.compatible(x, y):
                cands[x] = y
        points = sorted([(x, y - x) for x, y in self.known.items()] + [(x, y - x) for x, y in cands.items()])
        xs = [p[0] for p in points]
        added = 0
        for x, y in sorted(cands.items()):
            delta, sec = y - x, self.s12.section(x)
            lo, hi = bisect.bisect_left(xs, x - window), bisect.bisect_right(xs, x + window)
            support = sum(1 for a, d in points[lo:hi] if a != x and d == delta and self.s12.section(a) == sec)
            if support >= need and y not in taken:
                self.known[x] = y
                self.source[x] = ("中", 1, 0, "delta")
                taken.add(y)
                added += 1
        return added


    def accept_ptrval(self):
        """12 的 __DATA_CONST 指针常量已对应到 13 的指针常量时，12 槽里装的目标 → 13 常量里装的值
        （例：kOSBooleanTrue 槽 → 13 `_kOSBooleanTrue`，其目标 OSBoolean 对象 → 13 常量的值 0xfffffff00775fc10）。"""
        taken, added = set(self.known.values()), 0
        for x, y in list(self.known.items()):
            if self.s12.kind(x) != "dconst" or self.s13.kind(y) != "dconst":
                continue
            t12 = _slot12(self.s12, x)
            if t12 is None or t12 in self.known or self.s12.kind(t12) in ("code", "str"):
                continue
            t13 = struct.unpack("<Q", self.s13.k13.kernel.read(y, 8))[0]
            if t13 in taken or not self.s13.section(t13)[0] or not self.compatible(t12, t13):
                continue
            self.known[t12] = t13
            self.source[t12] = ("高", 0, 0, "ptrval")
            taken.add(t13)
            added += 1
        return added

    def accept_zero_delta(self, targets, window=0x40):
        """没有任何票的 A7 目标：同节 ±window 内最近的已对应邻居上下两侧偏移差相同；或只有一侧、但 12 归属内核且
        13 落点正好是导出符号。满足就收（12 的 page_size/page_mask/page_shift ↔ 13 的同名三个，间距相同）。"""
        taken, added = set(self.known.values()), 0
        xs = sorted(self.known)
        for x in sorted(targets):
            if x in self.known:
                continue
            sec = self.s12.section(x)
            i = bisect.bisect_left(xs, x)
            lo = xs[i - 1] if i and x - xs[i - 1] <= window and self.s12.section(xs[i - 1]) == sec else None
            hi = xs[i] if i < len(xs) and xs[i] - x <= window and self.s12.section(xs[i]) == sec else None
            deltas = {self.known[a] - a for a in (lo, hi) if a is not None}
            if len(deltas) != 1:
                continue
            y = x + deltas.pop()
            if self.votes_seen.get(x) and (y not in self.votes.get(x, ()) or self.votes[x].most_common(1)[0][0] != y):
                continue                                          # 有票但最高票不是邻居推出来的那个：不收
            both = lo is not None and hi is not None
            if not both and not (self.s12.owner(x) == KERNEL and y in self.s13.names):
                continue
            if y in taken or not self.compatible(x, y):
                continue
            self.known[x] = y
            self.source[x] = ("中", 0, 0, "delta0")
            taken.add(y)
            xs.insert(bisect.bisect_left(xs, x), x)
            added += 1
        return added


def _bounds(starts, address, limit=0x2000):
    i = bisect.bisect_right(starts, address)
    end = starts[i] if i < len(starts) else address + limit
    return min(end, address + limit)


def _call_starts(chunks):
    out = set()
    for base, raw in chunks:
        for _, target, kind in branch_sites(raw, base):
            if kind == "bl":
                out.add(target)
    return out


def sequences(s12, s13, funcs):
    """[(12 的引用行, 13 的引用行)]：共有 kext 整体一对 + 内核本体里已配对的函数各一对。"""
    k12, k13 = s12.k12, s13.k13
    out = []
    for bundle in k12.kexts:
        if bundle not in k13.kexts:
            continue
        c12, c13 = k12.code(bundle), k13.code(bundle)
        if c12 and c13:
            out.append((bundle, [r for b, raw in c12 for r in refs(b, raw)], [r for b, raw in c13 for r in refs(b, raw)]))
    base12, raw12 = s12.kernel_chunks[0]
    base13, raw13 = k13.kernel_text()
    starts12 = sorted(_call_starts([(base12, raw12)]))
    starts13 = sorted(_call_starts([(base13, raw13)]) | {a for a in s13.names if base13 <= a < base13 + len(raw13)})
    for a, b in funcs.items():
        if not (base12 <= a < base12 + len(raw12) and base13 <= b < base13 + len(raw13)):
            continue
        e12, e13 = _bounds(starts12, a), _bounds(starts13, b)
        r12 = refs(a, raw12[a - base12:e12 - base12])
        r13 = refs(b, raw13[b - base13:e13 - base13])
        if r12 and r13:
            out.append((f"fn {a:#x}", r12, r13))
    return out


# ---------------------------------------------------------------- 对外接口

_STATE = {}


def _sides():
    if "s12" not in _STATE:
        k12, k13 = K12(), K13()
        _STATE.update(k12=k12, k13=k13, s12=Side12(k12), s13=Side13(k13))
    return _STATE["s12"], _STATE["s13"]


def owner(address):
    """12 里一个数据地址的归属：'kernel' / bundle / 'unknown'。"""
    return _sides()[0].owner(address)


def a7_refs(s12, bundles=None):
    """{bundle: [(引用点, 地址, 种类)]}：A7 独有 kext 的引用（不含落在自身代码里的）。"""
    k12 = s12.k12
    out = {}
    for b in missing_kexts(k12, _STATE.get("k13") or K13()):
        if bundles and b not in bundles and b.split(".")[-1] not in bundles:
            continue
        lo, hi = s12.code_range[b]
        out[b] = [r for r in s12.module_refs()[b] if not lo <= r[1] < hi]
    return out


def _width12(kernel, site):
    """12 引用点装载的字节数（adrp 对的第二条或 ldr 字面量本身）；不是装载返回 0。"""
    for k in range(4):
        x = struct.unpack("<I", kernel.read(site + 4 * k, 4))[0]
        if (k == 0 and (x & 0x9f000000) == 0x90000000) or x == NOP:
            continue
        if (x & 0x3b000000) == 0x39000000:                        # ldr/str 无符号偏移
            size, vec, opc = x >> 30, (x >> 26) & 1, (x >> 22) & 3
            if not (vec and opc & 2) and not (opc or vec):
                return 0                                          # str
            return 16 if vec and opc & 2 else 1 << size
        if (x & 0x3b000000) == 0x18000000:                        # ldr 字面量
            return ((4, 8, 16, 0) if (x >> 26) & 1 else (4, 8, 4, 0))[x >> 30]
        return 0
    return 0


CATEGORIES = ("self", "a7", "dso", "str", "literal", "kernel", "shared", "unknown", "got", "code")


def classify(s12, bundle, missing, address, kinds):
    """A7 kext 引用的一个地址分类（kinds = 它在本 kext 里被访问的种类集合）：
    self 自己的 / a7 别的 A7 独有 kext 的（一起搬）/ dso 内核 Mach-O 头（__dso_handle，换成新 kext 自己的头）/
    str 字符串（按值复制）/ literal __TEXT.__const 里只被装载的字面量（合并后的 literal4/8/16 池，按值复制）/
    got 只被 ldr x 读的别人的 __DATA_CONST 指针槽 / code 别人的函数地址（查 pairs.json）/
    kernel、shared、unknown 要对应的数据对象。"""
    if address == s12.header:
        return "dso"
    k = s12.kind(address)
    if k == "code":
        return "code"
    o = s12.owner(address)
    if o == bundle:
        return "self"
    if o in missing:
        return "a7"
    if k == "str":
        return "str"
    if kinds == {LD8} and _slot12(s12, address) is not None:
        return "got"
    if k == "tconst" and kinds <= {LD, LD8}:
        return "literal"
    return {KERNEL: "kernel", UNKNOWN: "unknown"}.get(o, "shared")


def table(s12, rows=None):
    """{bundle: {地址: (类别, 本 kext 引用次数)}}。"""
    rows = rows or a7_refs(s12)
    missing = set(missing_kexts(s12.k12, _STATE.get("k13") or K13()))
    out = {}
    for bundle, items in rows.items():
        kinds, counts = defaultdict(set), Counter()
        for site, address, kind in items:
            kinds[address].add(kind)
            counts[address] += 1
        out[bundle] = {a: (classify(s12, bundle, missing, a, kinds[a]), counts[a]) for a in kinds}
    return out


def got_slots(s12=None, rows=None):
    """{12 槽地址: 12 槽里装的目标}：A7 kext 只用 ldr x 读的、别人（内核/共有 kext/unknown）的 __DATA_CONST 指针槽。"""
    s12 = s12 or _sides()[0]
    out = {}
    for bundle, entries in table(s12, rows).items():
        for address, (cat, _) in entries.items():
            if cat == "got":
                out[address] = _slot12(s12, address)
    return out


def literals(s12=None, rows=None):
    """{12 地址: 字节数}：A7 kext 装载的别人的 __TEXT.__const 字面量，字节数取各装载点宽度的最大值。"""
    s12 = s12 or _sides()[0]
    rows = rows or a7_refs(s12)
    cats = table(s12, rows)
    out = {}
    for bundle, items in rows.items():
        for site, address, kind in items:
            if cats[bundle][address][0] == "literal":
                out[address] = max(out.get(address, 0), _width12(s12.k12.kernel, site))
    return out


def _vtable_targets(s12, s13, known, slots):
    """GOT 式槽落在 12 虚表里的（super::f() 调用）：12 虚表头 →（锚点/投票得到的）13 虚表头，
    再用 vslots.slot_map 把 12 槽下标映到 13，读 13 槽里的函数。13 在 OSObject 层插了 `Dispatch(IORPC)`（有内核符号名），
    先把这类 13 独有槽从 13 列表里去掉再对齐，最后还原下标。slot_map 给不出的：取上下最近已映射槽的位移，两侧相同
    （或只有下侧、且两表长度差正好等于这个位移）直接用；否则用骨架相似度挑（最好 ≥ 0.4 且比次好高 0.15）。
    {12 槽: (13 目标, 12 下标, 13 下标, 途径)}，途径 map / shift / sim。"""
    from patches.lib.epitaxy.classes import data
    from patches.lib.epitaxy.classes.harvest import similarity
    from patches.lib.epitaxy.classes.vslots import slot_map
    k12, k13 = s12.k12, s13.k13
    out, cache = {}, {}
    for slot in slots:
        head = s12.vt.head(slot)
        if head is None or head not in known or s13.vt.count(known[head]) is None:
            continue
        if head not in cache:
            head13 = known[head]
            slots12 = data.slot_targets(k12.kernel, head, s12.vt.count(head))
            n13 = s13.vt.count(head13)
            full = [va_of(v) for v in struct.unpack(f"<{n13}Q", k13.kernel.read(head13 + 16, 8 * n13))]
            keep = [i for i, f in enumerate(full) if not (s13.names.get(f) or "").endswith("8DispatchE5IORPC")]
            reduced = [full[i] for i in keep]
            cache[head] = (full, keep, reduced, slots12, slot_map(k12, k13, slots12, reduced))
        full, keep, reduced, slots12, smap = cache[head]
        index = (slot - head - 16) // 8
        if index in smap:
            out[slot] = (full[keep[smap[index]]], index, keep[smap[index]], "map")
            continue
        below = [i for i in smap if i < index]
        above = [i for i in smap if i > index]
        lo = smap[max(below)] - max(below) if below else None
        hi = smap[min(above)] - min(above) if above else None
        if lo is not None and (lo == hi or (hi is None and len(reduced) - len(slots12) == lo)) and \
                0 <= index + lo < len(reduced):
            out[slot] = (full[keep[index + lo]], index, keep[index + lo], "shift")
            continue
        cands = sorted({index + d for d in (lo, hi) if d is not None and 0 <= index + d < len(reduced)})
        target = _slot12(s12, slot)
        scored = sorted(((similarity(k12, k13, target, reduced[c]), c) for c in cands), reverse=True)
        if scored and scored[0][0] >= 0.4 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.15):
            out[slot] = (full[keep[scored[0][1]]], index, keep[scored[0][1]], "sim")
    return out


def anchors(s12, s13):
    """强锚点：{12: 13}，以及 {12: 来源}。"""
    k12, k13 = s12.k12, s13.k13
    meta12 = metaclasses12_strict(k12)
    loose = {a: m["name"] for a, m in metaclasses12(k12).items() if m["name"]}
    _STATE["meta12_check"] = (len(meta12), len(loose), sum(1 for a, n in loose.items() if a in meta12 and meta12[a] != n),
                              sum(1 for a in loose if a not in meta12))
    meta13 = metaclasses13(k13)
    sym = k13.symbols
    known, source = {}, {}
    by_name = defaultdict(list)
    for a, name in meta12.items():
        by_name[name].append(a)
    for name, addrs in by_name.items():
        if len(addrs) == 1 and name in meta13:
            known[addrs[0]], source[addrs[0]] = meta13[name], "meta"
    # 类::metaClass 指针变量：12 __DATA_CONST 里唯一装着该元类对象的槽
    seg = next(s for s in k12.kernel.segs if s["name"] == "__DATA_CONST")
    q = np.frombuffer(k12.kernel.read(seg["vm"], seg["fs"]), dtype="<u8")
    vals = (q & np.uint64(0xfffffffff)) | np.uint64(0xfffffff000000000)
    mask = (q >> np.uint64(36)) != 0
    holders = defaultdict(list)
    wanted = set(known)
    for i in map(int, np.nonzero(mask)[0]):
        v = int(vals[i])
        if v in wanted:
            holders[v].append(seg["vm"] + 8 * i)
    for meta, slots in holders.items():
        target = sym.get(_meta_symbol(meta12[meta], "9metaClassE"))
        if len(slots) == 1 and target:
            known[slots[0]], source[slots[0]] = target, "metaptr"
    # 虚表：getMetaClass 槽返回的元类对象 → 类名 → 13 的 __ZTV<类名>（内核）或 13 里 getMetaClass 返回同名元类的虚表
    name12 = meta12
    name13 = {a: n for n, a in meta13.items()}
    v12 = _vtable_classes(k12.kernel, s12.vt, name12, chained=True)
    v13 = _vtable_classes(k13.kernel, s13.vt, name13, chained=False)
    where = {n: a for a, n in meta12.items()}
    for name, heads in v12.items():
        if len(heads) > 1:                                    # 没写 OSDeclare… 的子类继承了 getMetaClass：留与元类对象同归属的
            heads = [h for h in heads if s12.owner(h) == s12.owner(where[name])]
        if len(heads) != 1 or name == "OSMetaClass":
            continue
        target = sym.get(f"__ZTV{len(name)}{name}")
        if target is None and len(v13.get(name, ())) == 1:
            target = v13[name][0]
        n12, n13 = s12.vt.count(heads[0]), s13.vt.count(target) if target is not None else None
        if target is not None and n13 is not None and n12 - 4 <= n13 <= n12 * 1.5 + 16:   # 槽数差太多 = 认错了类
            known[heads[0]], source[heads[0]] = target, "vtmeta"
    return known, source


def _vtable_classes(kernel, spans, names, chained, probe=16):
    """{类名: [虚表头]}：虚表前 probe 个槽里第一个形如 `adrp x0; add x0,x0,#; ret`（getMetaClass）且返回已知元类对象的。"""
    out = defaultdict(list)
    for head in spans.heads:
        n = min(spans.count(head), probe)
        try:
            slots = struct.unpack(f"<{n}Q", kernel.read(head + 16, 8 * n))
        except ValueError:
            continue
        for value in slots:
            target = va_of(value) if chained else value
            try:
                a, b, c = struct.unpack("<III", kernel.read(target, 12))
            except (ValueError, struct.error):
                continue
            if (a & 0x9f00001f) != 0x90000000 or (b & 0xffc003ff) != 0x91000000 or c != 0xD65F03C0:
                continue
            imm = ((a >> 29) & 3) | (((a >> 5) & 0x7ffff) << 2)
            if imm & 0x100000:
                imm -= 0x200000
            meta = (target & ~0xfff) + (imm << 12) + ((b >> 10) & 0xfff)
            if meta in names:
                out[names[meta]].append(head)
            break
    return out


def build(write=True, rounds=4, log=print):
    """{12 数据地址: (13 地址, 来源, 把握)}，只含 A7 kext 引用到的（kernel/shared/unknown 类 + GOT 式槽里装的数据目标）。
    顺带算出 GOT 式槽的 13 目标（_STATE["got13"]：{12 槽: (13 目标, 途径)}，途径 pairs/datamap/vtable），一起写进 json。"""
    s12, s13 = _sides()
    known, source = anchors(s12, s13)
    c12, c13 = _STATE["meta12_check"], _STATE["meta13_check"]
    log(f"锚点 {len(known)}（" + "，".join(f"{k} {v}" for k, v in Counter(source.values()).items()) + "）；"
        f"12 元类 {c12[0]} 个（family.metaclasses12 {c12[1]} 个，其中名字不同 {c12[2]}、本扫描判为歧义或丢弃 {c12[3]}）；"
        f"13 元类扫描与内核导出符号核对 {c13[0]} 个、不一致 {c13[1]}，歧义丢弃 {c13[2]}")
    funcs = _func_pairs()
    m = Matcher(s12, s13, known, funcs)
    m.source.update(source)
    seqs = [(name, m.items12(r12), m.items13(r13)) for name, r12, r13 in sequences(s12, s13, funcs)]
    rows = a7_refs(s12)
    cats = table(s12, rows)
    missing = set(rows)
    slots = got_slots(s12, rows)
    targets = {a for entries in cats.values() for a, (c, _) in entries.items() if c in ("kernel", "shared", "unknown")}
    targets |= {t for t in slots.values()
                if s12.kind(t) not in ("code", "str") and s12.owner(t) not in missing and t != s12.header}
    log(f"序列 {len(seqs)} 对（共有 kext {sum(1 for n, _, _ in seqs if not n.startswith('fn '))}）")
    for round_ in range(rounds):
        votes, votes_alt = defaultdict(Counter), defaultdict(Counter)
        for _, i12, i13 in seqs:
            m.vote(i12, i13, votes, votes_alt)
        added = m.accept(votes, votes_alt)
        merged = defaultdict(Counter)
        for t in (votes, votes_alt):
            for x, counter in t.items():
                merged[x].update(counter)
        by_delta = m.accept_by_delta(merged)
        by_ptr = m.accept_ptrval()
        log(f"第 {round_ + 1} 轮：收 {added}，按偏移差成组收 {by_delta}，指针常量值 {by_ptr}，累计 {len(m.known)}")
        if not added and not by_delta and not by_ptr:
            break
    m.votes = defaultdict(Counter)
    for t in (votes, votes_alt):
        for x, counter in t.items():
            m.votes[x].update(counter)
    zero = m.accept_zero_delta(targets)
    log(f"零票目标按邻居偏移差收 {zero}")
    out = {}
    for x in targets:
        if x in m.known:
            src = m.source.get(x)
            out[x] = ((m.known[x], src[3] if len(src) > 3 else "vote", src[0]) if isinstance(src, tuple)
                      else (m.known[x], src, "高"))
    vt = _vtable_targets(s12, s13, m.known, slots)
    got13 = {}
    for slot, target in slots.items():
        # 虚表槽优先走虚表：12 里父类没覆盖、13 里覆盖了的（如某 AppleARMPlatform 类的 start），super::f() 在 13 应落到覆盖版
        if slot in vt and vt[slot][3] != "sim":
            got13[slot] = (vt[slot][0], "vtable")
        elif target in funcs:
            got13[slot] = (funcs[target], "pairs")
        elif target in out:
            got13[slot] = (out[target][0], "datamap")
        elif slot in vt:
            got13[slot] = (vt[slot][0], "vtable~sim")
    _STATE.update(matcher=m, got13=got13, vt=vt, cats=cats, rows=rows)
    if write:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(json.dumps(dict(
            pairs={hex(a): [hex(b), s, c, s13.name(b)] for a, (b, s, c) in sorted(out.items())},
            got={hex(a): hex(b) for a, b in sorted(slots.items())},
            got13={hex(a): [hex(b), how, s13.name(b)] for a, (b, how) in sorted(got13.items())},
            literals={hex(a): n for a, n in sorted(literals(s12, rows).items())},
        ), indent=0, ensure_ascii=False))
    return out


def load():
    raw = json.loads(OUTPUT.read_text())
    return {int(a, 16): (int(v[0], 16), v[1], v[2]) for a, v in raw["pairs"].items()}


# ---------------------------------------------------------------- CLI

def _neighbors(m, s12, s13, x, window=0x40):
    """未对应的 12 地址：同节 ±window 内最近的已对应邻居及其 13 名字（给人工判断用）。"""
    sec = s12.section(x)
    near = sorted((abs(a - x), a) for a in m.known if abs(a - x) <= window and a != x and s12.section(a) == sec)
    parts = []
    for _, a in near[:2]:
        y = m.known[a]
        parts.append(f"{a - x:+#x}:{s13.name(y) or hex(y)}")
    return f" 邻居 {' '.join(parts)}" if parts else ""


def main(argv):
    pairs = build()
    s12, s13 = _sides()
    m, got13, vt, cats, rows = (_STATE[k] for k in ("matcher", "got13", "vt", "cats", "rows"))
    funcs = _func_pairs()
    o = s12.owners()
    print("\n归属（每节被最长不降子列选中的地址 / 被引用的地址）：")
    for (seg, sect), (a, b) in sorted(o["stats"].items(), key=lambda kv: str(kv[0])):
        print(f"  {seg}.{sect:16s} {a:7d}/{b:7d}  {a / b:6.1%}")
    slots = got_slots(s12, rows)
    missing = set(rows)

    def done(cat, a):
        if cat in ("kernel", "shared", "unknown"):
            return a in pairs
        if cat == "got":
            return a in got13 or s12.kind(slots[a]) == "str" or s12.owner(slots[a]) in missing
        if cat == "code":
            return a in funcs
        return True

    print("\n每个 A7 kext 引用的不同地址（kernel/shared/unknown/got/code 为 已对应/总数，其余按值复制或随 kext 搬）：")
    total = defaultdict(set)
    lost = {}
    for bundle, entries in cats.items():
        if argv and bundle not in argv and bundle.split(".")[-1] not in argv:
            continue
        by = defaultdict(set)
        for a, (c, _) in entries.items():
            by[c].add(a)
            total[c].add(a)
            if not done(c, a):
                lost[a] = c
        print(f"  {bundle.split('.')[-1]:34s} " + "  ".join(
            f"{c} {sum(done(c, a) for a in by[c])}/{len(by[c])}" if c in ("kernel", "shared", "unknown", "got", "code")
            else f"{c} {len(by[c])}" for c in CATEGORIES))
    print("  合计" + " " * 32 + "  ".join(
        f"{c} {sum(done(c, a) for a in total[c])}/{len(total[c])}" if c in ("kernel", "shared", "unknown", "got", "code")
        else f"{c} {len(total[c])}" for c in CATEGORIES))
    how = Counter(h for _, h in got13.values())
    both = [(s, v) for s, v in vt.items() if slots[s] in funcs]
    agree = [s for s, v in both if funcs[slots[s]] == v[0]]
    print(f"\nGOT 式槽 {len(slots)} 个，新内核里的目标：" + "，".join(f"{k} {v}" for k, v in how.items()) +
          f"（虚表途径里 " + "，".join(f"{k} {v}" for k, v in Counter(v[3] for v in vt.values()).items()) +
          f"）；虚表途径与 pairs.json 都有的 {len(both)} 个里一致 {len(agree)}")
    for s, v in both:
        if funcs[slots[s]] != v[0]:
            print(f"  不一致：槽 {s:#x}（下标 {v[1]}→{v[2]}，{v[3]}）虚表给 {v[0]:#x} {s13.name(v[0]) or ''}，"
                  f"pairs.json 给 {funcs[slots[s]]:#x} {s13.name(funcs[slots[s]]) or ''}")
    counts, referrers = o["counts"], o["referrers"]
    print(f"\n未对应 {len(lost)} 个（旧内核全部引用次数 / 引用模块数；候选 = 最高票）：")
    for a in sorted(lost, key=lambda a: (lost[a], -counts.get(a, 0))):
        c = lost[a]
        shown = slots[a] if c == "got" else a
        seg, sect = s12.section(shown)
        votes = m.votes.get(shown)
        guess = ""
        if votes:
            (y, n), *rest = votes.most_common(2)
            guess = f"候选 {y:#x} {s13.name(y) or s13.kind(y)} {n} 票" + (f"（次 {rest[0][1]}）" if rest else "")
        if m.blocked.get(shown):
            (y, n), = m.blocked[shown].most_common(1)
            owner = next((k for k, v in m.known.items() if v == y), None)
            guess += f" 被占 {y:#x} {s13.name(y) or ''} {n} 票（已给 {owner:#x}）" if owner else ""
        extra = f"→ {shown:#x} " if c == "got" else ""
        if c != "got":
            guess += _neighbors(m, s12, s13, shown)
        print(f"  {a:#x} {c:7s} {extra}{seg}.{sect} 归属 {s12.owner(shown).split('.')[-1]} "
              f"引用 {counts.get(a, 0)}/{len(referrers.get(a, ()))}  {guess}")
    print(f"\n写到 {OUTPUT}")
