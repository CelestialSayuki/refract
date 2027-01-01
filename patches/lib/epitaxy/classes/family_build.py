"""把一组互相依赖的 A7 kext（一个"家族"）一起合成进同一个扩容后的 13 KC（离线，只产出文件，不碰设备）。

synth.py 一次只合成一个 kext，跨 kext 的引用没法解。这里先给每个成员算大小、统一分配地址，再用统一的
remap（任何成员的代码/对象 → 新地址；内核/共有 kext → 对应表）逐个生成各段字节，最后依次写入头链和 plist。

成员 spec（dict）：
  classes       [{name, new_name?, vtable, slots, base, meta, meta_object}]；父在前。
                base：内核基类四项（base12/base12_n/base13/base13_n）| {"of": 本 kext 内下标} | {"family": 12 里基类虚表起点}
  strings       {旧地址: 含 NUL 字节串}（__TEXT.cstring）。成员间同内容不合并，各放各的。
  blobs         [(旧起点, 旧终点)] 只读对象。含指针的放 __DATA_CONST（指针按 12 的链式重定位表精确改写并登记 KASLR），否则放 __TEXT。
  data          [(旧起点, 旧终点)] 可写对象（__DATA）；不在文件里的（bss）补零；含指针同样改写。
  got           {旧指针表槽: 槽里装的 12 地址}：值经统一 remap（函数/元类对象/别的成员的对象都行）。
  data_symbols  {12 地址: 13 地址}：内核数据对象。
  init/term/kmod_start/kmod_stop/kmod_version
  rename        {旧类名: 新类名}：只改本家族里同名冲突的类；字符串内容与 plist 里等于旧类名的值同步替换。
  bundle_id     新的 bundle id（默认不变）；rename_bundles 在 Family 上给所有成员的旧→新 id 表，plist 里整串替换并给依赖者补 OSBundleLibraries。
"""
import copy
import hashlib
import heapq
import json
import os
import struct
from bisect import bisect_right
from pathlib import Path

import numpy as np

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy import emit
from patches.lib.epitaxy.relocate import relocate_code
from patches.lib.kernel import kc_expand
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import data
from patches.lib.epitaxy.classes import enums
from patches.lib.epitaxy.classes.images import K12, K13
from patches.lib.epitaxy.classes.maps import known, load_auto
from patches.lib.epitaxy.classes.synth import (ioservice_map, KMOD_INFO_SIZE, KPI_LIBS, META_OBJ_SIZE, TEMPLATE, align, full_map, make_header,
                                      place_slot, rebuild_vtable, slot_pairs)
from patches.lib.epitaxy.classes.vharvest import FP
from patches.lib.kernel.image import Kernel
from patches.lib.kernel.kext_layout import allocate_layout, prelink_text_chain, verify_header_chain
from patches.lib.kernel.merged_kc import va_of
from patches.lib.parallel import _STARTED, FORK, Task, fork_map

PORT = port.current()


DATAMAP = PORT.derived / "datamap.json"


class Unresolved(Exception):
    pass


class Resolver:
    """12 地址 → 13 地址：自动对应 + 各成员的人工对应 + 内核元类对象（按类名）+ 数据符号。"""

    def __init__(self, bundles, data_symbols=None):
        self.auto = load_auto()
        self.manual = known()
        self.data_symbols = dict(data_symbols or {})
        dm = DATAMAP
        if dm.exists():
            for k, v in json.loads(dm.read_text())["pairs"].items():
                self.data_symbols.setdefault(int(k, 16), int(v[0], 16))
        self.k13 = K13()
        self._meta = None

    def meta_symbol(self, address):
        if self._meta is None:
            from patches.lib.epitaxy.classes.family import metaclasses12
            names = {a: m["name"] for a, m in metaclasses12(K12()).items()}
            names.update(PORT.KNOWN_META)
            sym = self.k13.symbols
            self._meta = {}
            for a, n in names.items():
                key = f"__ZN{len(n)}{n}10gMetaClassE"
                if key in sym:
                    self._meta[a] = sym[key]
        found = self._meta.get(address)
        if found is None:
            found = self._meta13_in_kext(address)
        return found

    def _meta13_in_kext(self, address):
        """13 里没有导出 gMetaClass 的类：它在 12 的哪个 kext 里，就去 13 的同名 kext 按类名找元类对象，大小一致才认。"""
        from patches.lib.epitaxy.classes.family import metaclasses12
        from patches.lib.epitaxy.classes import classes as classes_mod, inventory
        if not hasattr(self, "_k12meta"):
            k12 = K12()
            self._k12meta, self._owners = metaclasses12(k12), inventory.owner_table(k12)
            self._c13 = {}
        m = self._k12meta.get(address)
        if m is None:
            return None
        bundle = inventory.owner(self._owners, m["site"])
        if bundle not in self.k13.kexts:
            return None
        if bundle not in self._c13:
            self._c13[bundle] = classes_mod.classes13(self.k13, bundle)
        e = self._c13[bundle].get(m["name"])
        return e["meta"] if e and e["size"] == m["size"] else None

    def __call__(self, address):
        for table in (self.manual, self.auto, self.data_symbols):
            if address in table:
                return table[address]
        found = self.meta_symbol(address)
        if found is not None:
            return found
        raise Unresolved(address)


TRAMP_MAX = 512 if PORT.staged else 48        # 每个成员最多多少个改写跳板（偏移放不进原指令的访存/add；每个 32 字节），PORT.TRAMPS 可以单独加
EXTRA = 0x1000


class Member:
    def __init__(self, bundle, spec, k12):
        self.bundle, self.spec = bundle, spec
        self.stub = k12.stub(bundle)
        self.code = k12.kc.code(self.stub)
        self.new_id = spec.get("bundle_id", bundle)
        import numpy as _np
        w = _np.frombuffer(self.code[:len(self.code) // 4 * 4], dtype="<u4")
        self.adr_count = int(((w & 0x9f000000) == 0x10000000).sum())               # adr 指令数（最坏每条一个字面量）
        self.pool_off = align(len(self.code))
        # 虚拟 kext（没有 kmod 起止函数）：在自己的 __TEXT_EXEC 末尾放一个 `mov w0,#0; ret`。
        # 起止指针必须落在本 kext 的范围里，OSKext 否则报 "module start pointer is outside of kext range"，
        # 加载失败会连带拖垮所有依赖它的 kext（AppleARMWatchDogTimer → D2089PMU → DPTX → VXE380/ADBE0/AGXG3…）。
        self.noop_off = self.pool_off + 16 * self.adr_count
        self.has_noop = spec.get("kmod_start") is None or spec.get("kmod_stop") is None
        has_noop = self.has_noop
        self.tramp_off = self.noop_off + (16 if has_noop else 0)
        self.graft = PORT.GRAFTS.get(bundle)
        self.tramp_max = PORT.TRAMPS.get(bundle, TRAMP_MAX)
        self.graft_off = self.tramp_off + 32 * self.tramp_max                  # 每条远 adr 一个 16 字节跳板
        self.extra_off = self.graft_off + (4 * len(self.graft["words"]) if self.graft else 0)
        self.extra_code, self.written = {}, {}
        self.extra_used = 0                                                # 接口转接、挂钩等按目标版本加的小段代码
        self.exec_size = align(self.extra_off + (EXTRA if PORT.INTERFACES or PORT.WRITTEN or PORT.HOOKS else 0))


def _writes_or_branches(word, rd):
    """该指令是否改写 rd，或是分支/调用（扫描窗口到此为止）。store 的 Rt 位不是写。"""
    if (word & 0x7c000000) == 0x14000000 or (word & 0xfe000000) == 0xd6000000 or (word & 0x7e000000) in (0x34000000, 0x36000000) or (word & 0xff000010) == 0x54000000:
        return True
    store = (word & 0x3b000000) == 0x39000000 and not (word >> 22) & 1 or (word & 0x3e000000) == 0x28000000 and not (word >> 22) & 1
    return not store and (word & 31) == rd

def place_spans(cursor, objects, aligned):
    """给一组对象排新地址，返回 [(旧起点, 旧终点, 新起点)]。
    12 里首尾相接的对象搬后仍首尾相接：一张表中间某处被代码直接引用时会拆成两块，代码仍会从表头按下标跨过去访问。
    新地址保持对 16 的余数（ldr q 的字面量）；串里有要保持页内偏移的块（同一条 adrp 的多个使用者、协处理器固件）时整串保持页内偏移。"""
    spans, i = [], 0
    while i < len(objects):
        j = i + 1
        while j < len(objects) and objects[j][0] == objects[j - 1][1]:
            j += 1
        chain = objects[i:j]
        cursor += (chain[0][0] - cursor) % (0x1000 if any(o in aligned for o in chain) else 16)
        for lo, hi in chain:
            spans.append((lo, hi, cursor + lo - chain[0][0]))
        cursor += chain[-1][1] - chain[0][0]
        i = j
    return spans


class Placed:
    """搬好位置的区间 [(旧起点, 旧终点, 新起点)]：给旧地址，得新地址或 None。盖在一起的，排前面的算。"""

    def __init__(self, rows):
        self.starts, self.rows = [], []
        todo, cover = sorted((lo, i) for i, (lo, _, _) in enumerate(rows)), []
        cuts = sorted({x for lo, hi, _ in rows for x in (lo, hi)})
        for at, end in zip(cuts, cuts[1:]):
            while todo and todo[0][0] <= at:
                heapq.heappush(cover, heapq.heappop(todo)[1])
            while cover and rows[cover[0]][1] <= at:
                heapq.heappop(cover)
            if cover:
                lo, _, new = rows[cover[0]]
                self.starts.append(at)
                self.rows.append((end, new - lo))

    def __call__(self, address):
        i = bisect_right(self.starts, address) - 1
        if i >= 0 and address < self.rows[i][0]:
            return address + self.rows[i][1]
        return None


class FamilyBuilder:
    def __init__(self, members, out_dir, rename_bundles=None, expand=None, input_path=None,
                 rewrite_offsets=True, strip=()):
        """碰到 12 没有 13 对应的函数/数据一律报错（Unresolved）。
        strip：要从 KC 的 prelink 信息里剥掉的 13 原版 bundle id（被合成 kext 顶替的）。
        rewrite_offsets：代码重定位前按 rewrite 计划改写机器码里写死的虚表槽/B 基类字段/实例大小偏移
        （True 全部成员，False 不改 = 旧产物，或给一组 bundle 只改这些）。"""
        self.rewrite_offsets = rewrite_offsets
        self._rewrite_ctx = None
        self.typing, self.typed = {}, {}                                # 还在后台推的指针类型 {bundle: Task}；推完用过的 {bundle: store}
        self._ahead, self._scout = {}, None                             # 成员 → 提前在子进程里做的分析；探路子进程里的分析回调
        self.rewrite_report = {}
        self.input_path = input_path or PORT.K13_PATH
        self.k12, self.k13 = K12(), K13()
        self.members = [Member(b, s, self.k12) for b, s in members]
        self.out = Path(out_dir)
        self.rename_bundles = rename_bundles or {}
        self.strip = list(strip)
        self.ctor_paired = {}
        self.expand_sizes = expand
        self.pointers = self.k12.kc.pointer_slots()
        merged_symbols = {}
        for m in self.members:
            merged_symbols.update(m.spec.get("data_symbols", {}))
        self.resolve = Resolver([m.bundle for m in self.members], merged_symbols)
        self.unresolved = {}
        self.table_rows = set()
        self.pure13 = self.k13.symbols.get("___cxa_pure_virtual")
        self.noop_code = self.k13.symbols.get("_pmap_in_ppl")
        self._owner_ranges = None
        self.noop_hits = {}
        base, raw = self.k12.kernel_text()
        self.k12_text = (base, base + len(raw))
        self.where = {}
        self.guesses = {}
        self.deps = {}                                                  # 成员 bundle → 依赖的 13 里的 bundle / 其它成员的 bundle
        self._k13_ranges = None
        self.cur = None
        self.ctx = "?"

    # ---- 工具
    def _group(self, m):
        """同一条 adrp 的多个使用者（add/ldr…）落在不同对象里时，这些对象要合并成一块、保持相对偏移，
        否则搬迁后落在不同页，relocate_code 无法用同一条 adrp 同时指向它们。返回 (strings, blobs, data, 需要保持页内偏移的块集合)。"""
        spec = m.spec
        items = [(a, a + len(raw), "s") for a, raw in spec["strings"].items()]
        items += [(lo, hi, "b") for lo, hi in spec.get("blobs", [])]
        items += [(lo, hi, "d") for lo, hi in spec.get("data", [])]
        items.sort()
        parent = list(range(len(items)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            parent[find(a)] = find(b)
        starts = [it[0] for it in items]

        def item_of(t):
            i = bisect_right(starts, t) - 1
            return i if i >= 0 and items[i][0] <= t < items[i][1] else None
        for i in range(len(items) - 1):                                   # 重叠的先合并
            if items[i][1] > items[i + 1][0]:
                union(i, i + 1)
        # 试跑一遍重定位：让每个对象落在互不相同的页，收集"同一条 adrp 够到多个对象"的冲突
        base_new = 0xfffffff00a000000
        code_new = 0xfffffff005f00000

        def fake(a):
            if m.stub.code <= a < m.stub.end:
                return code_new + a - m.stub.code
            k = item_of(a)
            if k is not None:
                return base_new + k * 0x100000 + (a - items[k][0])
            return code_new + 0x100                                       # 外部目标：放在代码附近，分支编码不越界
        conflicts = []
        try:
            relocate_code(m.code, m.stub.code, fake, adr_far=lambda old, pc, target, rd: 0x14000000, conflicts=conflicts)
        except ValueError:
            pass
        for olds in conflicts:
            ks = sorted({item_of(a) for a in olds if item_of(a) is not None})
            for k in ks[1:]:
                union(ks[0], k)
        groups = {}
        for i in range(len(items)):
            groups.setdefault(find(i), []).append(i)
        strings, blobs, datas, aligned = {}, [], [], set()
        for idxs in groups.values():
            if len(idxs) == 1:
                lo, hi, kind = items[idxs[0]]
                if kind == "s":
                    strings[lo] = spec["strings"][lo]
                elif kind == "b":
                    blobs.append((lo, hi))
                else:
                    datas.append((lo, hi))
                if kind != "s" and lo % 0x1000 == 0 and hi - lo >= 0x1000:        # 整页起头的大块（协处理器固件等）搬后要仍然页对齐，否则对方按页边界取镜像会错位
                    aligned.add((lo, hi))
                continue
            lo, hi = min(items[i][0] for i in idxs), max(items[i][1] for i in idxs)
            kinds = {items[i][2] for i in idxs}
            if any(items[i][2] == "s" and spec["strings"][items[i][0]].rstrip(b"\0").decode("latin1") in spec.get("rename", {}) for i in idxs):
                raise ValueError(f"{m.bundle}: 被改名的类名字符串与别的对象共用同一条 adrp，无法分开改名")
            (datas if "d" in kinds else blobs).append((lo, hi))
            aligned.add((lo, hi))
        return strings, sorted(blobs), sorted(datas), aligned

    def _has_pointers(self, lo, hi):
        return any(a in self.pointers for a in range(lo, hi, 8))

    def _read(self, lo, hi):
        try:
            return self.k12.kernel.read(lo, hi - lo)
        except ValueError:
            return bytes(hi - lo)                                      # bss：不在文件里

    # ---- 布局（先把所有成员的大小算出来，再统一分配地址）
    def plan(self):
        grouped = fork_map(self._group, self.members, cost=lambda m: len(m.code))
        for m, group in zip(self.members, grouped):
            spec = m.spec
            strings, blobs, datas, m.aligned = group
            m.blobs_ro = [(lo, hi) for lo, hi in blobs if not self._has_pointers(lo, hi)]
            m.blobs_ptr = [(lo, hi) for lo, hi in blobs if self._has_pointers(lo, hi)]
            m.strings = dict(strings)
            rename = spec.get("rename", {})
            m.string_bytes = {}
            for old, raw in m.strings.items():
                text = raw[:-1].decode("latin1")
                m.string_bytes[old] = (rename[text].encode() + b"\0") if text in rename else raw
            # 类
            cls = spec["classes"]
            m.n12, m.n13, m.p12 = [], [], []
            for c in cls:
                if c["vtable"] is None:                                     # 抽象类且没有任何代码引用它的类虚表：不需要
                    c["_own"], c["_n13"], c["_base12_n"], c["_base13_n"] = [], 0, 0, 0
                    c["_meta_own"] = data.slot_targets(self.k12.kernel, c["meta"]["vtable"], c["meta"]["slots"])
                    c["_meta_n13"] = c["meta"]["base13_n"] + max(0, len(c["_meta_own"]) - c["meta"]["base12_n"])
                    continue
                own = data.slot_targets(self.k12.kernel, c["vtable"], c["slots"])
                meta_own = data.slot_targets(self.k12.kernel, c["meta"]["vtable"], c["meta"]["slots"])
                base = c["base"]
                if "of" in base:
                    p = cls[base["of"]]
                    c["_base12_n"], c["_base13_n"] = len(p["_own"]), p["_n13"]
                elif "family" in base:
                    p = self.family_class(base["family"])
                    c["_base12_n"], c["_base13_n"] = len(p["_own"]), p["_n13"]
                else:
                    c["_base12_n"], c["_base13_n"] = base["base12_n"], base["base13_n"]
                c["_own"], c["_meta_own"] = own, meta_own
                c["_n13"] = c["_base13_n"] + max(0, len(own) - c["_base12_n"])
                c["_sec"] = data.secondaries(self.k12.kernel, c["vtable"], c["slots"])          # 多重继承的次级虚表（自己的代码，整块带走）
                at12, at13 = 16 + 8 * len(own), 16 + 8 * c["_n13"]
                c["_sec_old"], c["_sec_new"] = [], []
                for _, targets in c["_sec"]:
                    c["_sec_old"].append(at12 + 16); c["_sec_new"].append(at13 + 16)       # 次级虚表槽 0 相对虚表起点的偏移（构造函数里 add x,x,#偏移 取到）
                    at12 += 16 + 8 * len(targets); at13 += 16 + 8 * len(targets)
                c["_meta_n13"] = c["meta"]["base13_n"] + max(0, len(meta_own) - c["meta"]["base12_n"])
            # 各段大小
            header_size = 32 + struct.unpack_from("<I", self.k13.kernel.data, self.k13.kernel.offset(
                self.k13.kernel.kexts[TEMPLATE]["_PrelinkExecutableLoadAddr"]) + 20)[0]
            off = align(header_size)
            m.ro_off = off
            slack = lambda lo, hi: align(hi - lo) + (0xfff if (lo, hi) in m.aligned else 0xf)
            off += sum(slack(lo, hi) for lo, hi in m.blobs_ro)
            m.cstring_off = off
            m.cstring_size = sum(len(v) for v in m.string_bytes.values())
            m.text_size = align(m.cstring_off + m.cstring_size, 16)
            m.got = list(spec.get("got", {}))
            m.dc_got_off = 0
            m.dc_init_off = align(8 * len(m.got))
            m.dc_term_off = m.dc_init_off + 8 * len(spec["init"])
            m.dc_ptr_off = align(m.dc_term_off + 8 * len(spec["term"]), 16)
            cursor = m.dc_ptr_off + sum(slack(lo, hi) for lo, hi in m.blobs_ptr)
            cursor = align(cursor, 16)                                 # 虚表 16 字节对齐（前面的块 slack 带 0xf，会把虚表落到奇数地址）
            for c in cls:
                c["_class_off"] = cursor
                head = 0 if c["vtable"] is None else 16 + 8 * c["_n13"] + sum(16 + 8 * len(t) for _, t in c.get("_sec", []))
                c["_embed_at"] = head
                head += 0 if c["vtable"] is None else sum(16 + 8 * len(t) for _, t in self._new_interfaces(c))
                c["_meta_off"] = cursor + head
                cursor = c["_meta_off"] + 16 + 8 * c["_meta_n13"]
            m.abstract = self._abstract_tables(m)
            m.dc_size = align(cursor, 16)
            m.data_objs = list(datas)
            m.meta_off = KMOD_INFO_SIZE
            m.data_off = align(m.meta_off + META_OBJ_SIZE * len(cls), 16)
            data_size = m.data_off + sum(slack(lo, hi) for lo, hi in m.data_objs)
            m.hook_off = {}                                                  # 挂钩用的缓冲区
            for site, (_, size) in PORT.HOOKS.get(m.bundle, {}).items():
                m.hook_off[site] = align(data_size, 16)
                data_size = m.hook_off[site] + size
            m.data_size = align(data_size, 16)
            m.common_size = m.data_size - KMOD_INFO_SIZE

    def _new_interfaces(self, c):
        """目标版本的基类新内嵌的接口对象：[(对象内偏移, [新内核的槽…])]；登记了 INTERFACES 的类族才看。"""
        if not PORT.INTERFACES:
            return []
        reg = self._ctx().reg
        chain = reg.chain(c["name"])
        if not any(x in PORT.INTERFACES for x in chain):
            return []
        base = next((x for x in chain if not reg.ported(x)), None)
        kept, up = base and reg.vt12(base), base and reg.vt13(base)
        if not up or PORT.PURE12 in c["_own"] or kept and (len(c["_own"]) < len(kept[1]) or data.secondaries(self.k12.kernel, kept[0], len(kept[1]))):
            return []
        return [((1 << 64) - top, slots) for top, slots in data.secondaries(self.k13.kernel, up[0] - 16, len(up[1]))]

    def _embed(self, m, c, slots, remap):
        """c 的附加虚表内容（新地址）：INTERFACES 登记的接口方法转给本类旧槽里的实现；基类那份转到主虚表、而主虚表这一槽被本类覆盖了的，跟着转。"""
        reg = self._ctx().reg
        wanted = {k: v for x in reg.chain(c["name"]) for k, v in PORT.INTERFACES.get(x, {}).items()}
        tables = self._new_interfaces(c)
        if not tables:
            return []
        base = next(x for x in reg.chain(c["name"]) if not reg.ported(x))
        up = reg.vt13(base)[1]
        own = lambda a: any(lo <= a < hi for lo, hi, _, _ in self.code_ranges)
        out, used = [], False
        for at, table in tables:
            row = []
            for i, f in enumerate(table):
                old = wanted.get(at, {}).get(i)
                to = None
                if old is not None and own(c["_own"][old]):
                    to = remap(c["_own"][old])
                else:
                    first, second = struct.unpack("<2I", self.k13.kernel.read(f, 8))
                    target = isa.branch_target(second, f + 4) if first == 0xd1000000 | at << 10 and second >> 26 == 5 else None      # sub x0, x0, #at; b
                    to = next((slots[j] for j, x in enumerate(up) if x == target and slots[j] != self.rebase(x)), None) if target else None
                if to is None:
                    row.append(self.rebase(f))
                    continue
                used = True
                thunk = self._extra(m, 8)
                m.extra_code[thunk] = struct.pack("<2I", 0xd1000000 | at << 10, isa.b(thunk + 4, to))
                row.append(thunk)
            out.append((at, row))
        if not used:
            return []
        missed = {(at, i) for at, t in wanted.items() for i in t} - {(at, i) for at, row in out for i in range(len(row)) if row[i] != self.rebase(dict(tables)[at][i])}
        if any(own(c["_own"][wanted[at][i]]) for at, i in missed):
            raise ValueError(f"{c['name']}: 登记的接口方法没接上 {sorted(missed)}")
        return out

    def _extra(self, m, size):
        at = m.va["__TEXT_EXEC"] + m.extra_off + m.extra_used
        m.extra_used += (size + 3) & ~3
        if m.extra_used > EXTRA:
            raise ValueError(f"{m.bundle}: 附加代码放不下")
        return at

    def _fill_interfaces(self, m, c, heads, relocated):
        """构造函数填主虚表指针的地方跟着填上附加虚表指针。"""
        base, code, done = m.stub.code, m.code, 0
        words = struct.unpack(f"<{len(code) // 4}I", code[:len(code) // 4 * 4])
        for i in range(len(words) - 1):
            a = base + 4 * i
            if isa.address_target(words[i], words[i + 1], a) not in (c["vtable"], c["vtable"] + 16):
                continue
            reg = words[i] & 31
            site = next((j for j in range(i + 2, min(i + 7, len(words))) if words[j] & 0xfffffc1f == 0xf9000000 | reg), None)      # str x<reg>, [对象]
            if site is None:
                raise ValueError(f"{a:#x}: {c['name']} 的虚表地址没有填进对象")
            this, exec_va = words[site] >> 5 & 31, m.va["__TEXT_EXEC"]
            here = self._extra(m, 4 * (2 + 3 * len(heads)))
            out = [words[site]]
            for k, (at, head) in enumerate(heads):
                out += struct.unpack("<2I", isa.address(here + 4 + 12 * k, head, 17)) + (0xf9000000 | at // 8 << 10 | this << 5 | 17,)
            out.append(isa.b(here + 4 * len(out), exec_va + 4 * site + 4))
            m.extra_code[here] = struct.pack(f"<{len(out)}I", *out)
            struct.pack_into("<I", relocated, 4 * site, isa.b(exec_va + 4 * site, here))
            done += 1
        if not done:
            raise ValueError(f"{c['name']}: 没找到填虚表的构造函数")

    def family_class(self, vtable12):
        for m in self.members:
            for c in m.spec["classes"]:
                if c["vtable"] == vtable12 and "_n13" in c:
                    return c
        raise ValueError(f"家族里找不到虚表 {vtable12:#x} 的类（成员顺序要基类在前）")

    def allocate(self):
        k13 = self.k13
        up = lambda v: (v + 0x3fff) & ~0x3fff
        pt = next(x for x in k13.kernel.segs if x["name"] == "__PRELINK_TEXT")
        margin = pt["vm"] - (pt["vm"] & ~0x1fffff)                         # 不动 iBoot 取的 2MB 对齐基址时 E+P 的上限
        E = up(sum(m.exec_size for m in self.members) + 0x4000)       # __PLK_TEXT_EXEC 增量（代码）
        P = up(sum(align(m.text_size, 64) for m in self.members) + 0x4000)   # __PRELINK_TEXT 增量（头+只读数据+字符串）
        D = up(sum(m.dc_size + m.data_size for m in self.members) + 0x4000)
        I = up(0x4000 * len(self.members) + 0x4000)
        sizes = self.expand_sizes or (E, P, D, I)
        self.moved_base = sizes[0] + sizes[1] > margin
        report = kc_expand.build(self.input_path, self.out / "expanded", skip_stub=True, sizes=sizes, allow_base_move=self.moved_base)
        self.target = Kernel(report["output_kernel"])
        self.expand_report = report
        reserved, tail = [], prelink_text_chain(self.target)[1]
        for m in self.members:
            class Donor:
                def ksegments(self_, bundle, m=m):
                    return [dict(name="__TEXT", vs=m.text_size, fs=m.text_size),
                            dict(name="__TEXT_EXEC", vs=m.exec_size, fs=m.exec_size),
                            dict(name="__DATA_CONST", vs=m.dc_size, fs=m.dc_size), dict(name="__DATA", vs=m.data_size, fs=m.data_size)]
            where = allocate_layout(Donor(), self.target, m.new_id, reserved=reserved, text_tail=tail, replaces=m.new_id in self.strip and m.new_id in self.target.kexts)
            sizes = {"__TEXT": m.text_size, "__TEXT_EXEC": m.exec_size, "__DATA_CONST": m.dc_size, "__DATA": m.data_size}
            m.va = {name: loc[0] for name, loc in where.items()}
            for name, size in sizes.items():
                reserved.append((m.va[name], m.va[name] + size, f"{m.bundle}/{name} allocated"))
            tail = m.va["__TEXT"] + ((m.text_size + 63) & ~63)

    # ---- 统一 remap
    def build_maps(self):
        self.code_ranges = []                                           # (旧 lo, 旧 hi, 新 lo)
        self.spans = []                                                 # (旧 lo, 旧 hi, 新 lo) 数据对象
        self.direct = {}
        self.direct_owner, self.got_target = {}, {}
        for m in self.members:
            before = set(self.direct)
            self.code_ranges.append((m.stub.code, m.stub.end, m.va["__TEXT_EXEC"], m.bundle))
            m.span_ro = place_spans(m.va["__TEXT"] + m.ro_off, m.blobs_ro, m.aligned)
            m.span_ptr = place_spans(m.va["__DATA_CONST"] + m.dc_ptr_off, m.blobs_ptr, m.aligned)
            m.span_data = place_spans(m.va["__DATA"] + m.data_off, m.data_objs, m.aligned)
            self.spans += m.span_ro + m.span_ptr + m.span_data
            m.string_va, cursor = {}, m.va["__TEXT"] + m.cstring_off
            for old, raw in m.string_bytes.items():
                m.string_va[old] = cursor; cursor += len(raw)
            for i, c in enumerate(m.spec["classes"]):
                self.direct[c["meta_object"]] = m.va["__DATA"] + m.meta_off + META_OBJ_SIZE * i
                if c["vtable"] is not None:
                    self.direct[c["vtable"]] = m.va["__DATA_CONST"] + c["_class_off"]
                self.direct[c["meta"]["vtable"]] = m.va["__DATA_CONST"] + c["_meta_off"]
            for key in set(self.direct) - before:
                self.direct_owner[key] = m.bundle
            # 合并式内核里大家共用的常数、指针表：放在谁那里谁都能读，不算依赖它（算的话会成环，AMFI 加载不了）；指针要看指向谁
            self.direct |= m.string_va
            for i, old in enumerate(m.got):
                self.direct[old] = m.va["__DATA_CONST"] + m.dc_got_off + 8 * i
                self.got_target[old] = m.spec["got"][old]
            m.own_code, m.own_data = Placed([self.code_ranges[-1][:3]]), Placed(m.span_ro + m.span_ptr)
        self.placed = Placed(self.spans)

    def _owner13(self, address):
        if self._k13_ranges is None:
            rows = []
            for b in self.k13.kexts:
                try:
                    for sg in self.k13.kernel.ksegments(b):
                        if sg["name"] in ("__TEXT_EXEC", "__DATA_CONST", "__DATA", "__TEXT") and sg["vs"]:
                            rows.append((sg["vm"], sg["vm"] + sg["vs"], b))
                except Exception:
                    continue
            self._k13_ranges = sorted(rows)
            self._k13_starts = [r[0] for r in self._k13_ranges]
        i = bisect_right(self._k13_starts, address) - 1
        if i >= 0 and self._k13_ranges[i][0] <= address < self._k13_ranges[i][1]:
            return self._k13_ranges[i][2]
        return None

    def _in_stripped(self, address):
        """address 落在被剥掉的 13 kext 的任何段里。"""
        if getattr(self, "_stripped_ranges", None) is None:
            self._stripped_ranges = []
            for b in self.strip:
                for sg in self.k13.kernel.ksegments(b):
                    if sg["vs"]:
                        self._stripped_ranges.append((sg["vm"], sg["vm"] + sg["vs"]))
        return any(lo <= address < hi for lo, hi in self._stripped_ranges)

    def _dep(self, target, member=None):
        if self.cur is None:
            return
        owner = member or self._owner13(target)
        if owner and owner != self.cur.bundle and owner != self.cur.new_id:
            self.deps.setdefault(self.cur.bundle, set()).add(owner)

    def _abstract_tables(self, m):
        """{抽象类虚表: 旧槽数}：spec 里没有类虚表、代码却引用到（构造、析构途中用，或直接调父类实现）的。留在原处、保持旧布局：
        代码按旧偏移取槽，后面还紧跟着次级虚表。"""
        done, reg = {c["vtable"] for c in m.spec["classes"]}, self._ctx().reg
        return {vt: reg.info12[name]["n"] for vt, name in reg.vt_name12.items()
                if PORT.STEPS and vt not in done and reg.info12[name]["owner"] == m.bundle and any(lo <= vt < hi for lo, hi in m.blobs_ptr)}

    def _abstract_slot(self, vt, i, f, remap):
        """抽象类虚表里的一槽：继承来的按基类槽映射取新内核的实现，新内核删掉了的不会再有人调，指到 panic。"""
        reg = self._ctx().reg
        base = next(x for x in reg.chain(reg.vt_name12[vt]) if not reg.ported(x))
        old, new = reg.vt12(base)[1], reg.vt13(base)[1]
        if f == PORT.PURE12:
            return self.pure13
        if i >= len(old) or f != old[i]:
            return remap(f)
        j = reg.slot_map(base)[0].get(i, (None,))[0]
        return self.rebase(new[j]) if j is not None else self.k13.symbols["_panic"]

    def _same_body(self, f, g):
        """本 kext 的虚函数和基类的是同一份头文件内联编出来的两份。"""
        own = lambda a: any(lo <= a < hi for lo, hi, _, _ in self.code_ranges)
        return own(f) and PORT.PURE12 not in (f, g) and data.body(self.k12.kernel, f) == data.body(self.k12.kernel, g)

    def _written(self, address):
        """新内核里全被内联、没有单独一份的小函数：在用到它的 kext 里补写一份。"""
        m, words = self.cur, PORT.WRITTEN[address]
        if address not in m.written:
            raw = self.k12.kernel.read(address, 4 * words) if isinstance(words, int) else struct.pack(f"<{len(words)}I", *words)
            m.written[address] = at = self._extra(m, len(raw))
            m.extra_code[at] = raw
        return m.written[address]

    def _hooks(self, m, relocated):
        """HOOKS：一条指令换成一段代码，做完回到下一条；("data", 寄存器) 取缓冲区地址。"""
        for site, (words, _) in PORT.HOOKS.get(m.bundle, {}).items():
            buffer, pc = m.va["__DATA"] + m.hook_off[site], m.va["__TEXT_EXEC"] + site - m.stub.code
            at, code = self._extra(m, sum(8 if isinstance(x, tuple) else 4 for x in words) + 4), b""
            for x in words:
                code += isa.address(at + len(code), buffer, x[1]) if isinstance(x, tuple) else struct.pack("<I", x)
            m.extra_code[at] = code + struct.pack("<I", isa.b(at + len(code), pc + 4))
            struct.pack_into("<I", relocated, site - m.stub.code, isa.b(pc, at))

    def remap(self, address):
        if address in PORT.WRITTEN and self.cur is not None:
            return self._written(address)
        if address == 0xfffffff007004000 and self.cur is not None:               # __dso_handle：12 内核 Mach-O 头 → 当前成员自己的头
            return self.cur.va["__TEXT"]
        if self.cur is not None and (to := self.cur.own_code(address)) is not None:
            return to
        for lo, hi, new, owner in self.code_ranges:
            if lo <= address < hi:
                self._dep(0, owner)
                return new + address - lo
        if address == PORT.PURE12 and PORT.STEPS:
            return self.pure13
        if address in self.direct:
            if address in self.got_target:
                self.remap(self.got_target[address])
            else:
                self._dep(0, self.direct_owner.get(address))
            return self.direct[address]
        if PORT.STEPS and self.cur is not None and (to := self.cur.own_data(address)) is not None:      # 几个 kext 各带了一份的常数，用自己那份；可写的只有一份，大家共用
            return to
        if (to := self.placed(address)) is not None:
            return to
        try:
            result = self.resolve(address)
            self._dep(result)
            return result
        except Unresolved:
            if self.noop_code and self.k12_text[0] <= address < self.k12_text[1] and self._is_noop(address):
                self.noop_hits[address] = self.noop_hits.get(address, 0) + 1
                return self.noop_code
            if self.k12_text[0] <= address < self.k12_text[1]:
                ctor = self._thunk_pair(address)
                if ctor:
                    self.ctor_paired[address] = ctor
                    self._dep(ctor)
                    return ctor
            reg = self._ctx().reg if PORT.STEPS else None
            if reg and address in reg.vt_name12 and (table := reg.vt13(reg.vt_name12[address])):      # 留用底座的类：按类名对虚表
                to = self.rebase(table[0] - 16)
                self._dep(table[0] - 16)
                return to
            if (to := self._ctx().elsewhere(address, self.cur and self.cur.bundle)) is not None:
                self._dep(to)
                return self.rebase(to)
            self.unresolved[address] = self.unresolved.get(address, 0) + 1
            self.where.setdefault(address, set()).add(self.ctx)
            return address                                              # 先占位，最后统一报告

    def rebase(self, to):
        """原版新内核地址 → 扩容后的（kc_expand 可能把 __PRELINK_TEXT 整段下移）。"""
        was, now = (next(x for x in k.segs if x["name"] == "__PRELINK_TEXT") for k in (self.k13.kernel, self.target))
        return to + now["vm"] - was["vm"] if was["vm"] <= to < was["vm"] + was["vs"] else to

    # ---- 生成
    def build(self):
        self.plan()
        self.allocate()
        self.build_maps()
        image = bytearray(self.target.data)
        self.slide_all, self.pieces_all, self.audits = {}, {}, {}
        self._analyze_ahead(image)
        for m in self.members:
            self.emit(m, image)
        self._check_slot_maps()
        missed = {t + 48 * i for t, (_, n) in PORT.METHOD_TABLES.items() for i in range(n)} | set(PORT.DATA_EDITS)
        missed -= self.table_rows
        if missed and any(m.bundle == "com.apple.AGXG3" for m in self.members):      # 目前登记的都在 AGXG3 里
            raise ValueError("METHOD_TABLES/DATA_EDITS 登记了但没搬到：" + " ".join(hex(a) for a in sorted(missed)))
        if getattr(self, "open_items", None):
            raise ValueError("漏改账本还有没定论的访问，逐个查清后按 ledger.py 开头的写法登记：\n  " + "\n  ".join(self.open_items))
        if self.unresolved:
            lines = [f"{a:#x} ×{n} 于 {sorted(self.where.get(a, []))}" for a, n in sorted(self.unresolved.items())]
            raise Unresolved(f"{len(lines)} 个旧内核地址没有对应：\n  " + "\n  ".join(lines))
        return self.finish(image)

    def _analyze_ahead(self, image):
        """rewrite.analyze 占大头，而它只依赖各成员虚表重建定下的槽映射，不依赖前面成员的代码段：
        先 fork 一个探路进程按原次序只走各成员的虚表部分，到该分析时就地再 fork 一个去算（那一刻的状态与顺序执行时相同），
        结果直接送回本进程，_rewrite_code 取用。"""
        if self.rewrite_offsets is not True:
            return
        self._ctx().reg.size13("")                                       # 各分析进程都要用的先算好，让它们继承
        self._ahead = {m.bundle: Task() for m in self.members}

        def scout():
            running = []
            self._scout = lambda m: running.append(self._ahead[m.bundle].start(lambda: self._analyze(m)))
            for m in self.members:
                self.emit(m, image)
            for process in running:
                process.join()
        process = FORK.Process(target=scout)
        process.start()
        _STARTED.append((os.getpid(), process))

    def _check_slot_maps(self):
        """代码改写用的槽映射（rewrite_classes）必须和这里重建出的虚表一致：每个有虚表的类，13 槽数相同、每个 12 槽下标的 13 位置相同。
        不一致 = 改写出的虚调用槽号和对象真实虚表对不上（上机必崩），构建直接报错。"""
        reg = self._ctx().reg
        bad = []
        for m in self.members:
            for c in m.spec["classes"]:
                if c["vtable"] is None or "_map" not in c:
                    continue
                sm = reg.slot_map(c["name"])
                if sm is None:
                    continue
                if sm[2] != c["_n13"]:
                    bad.append(f"{c['name']}: 改写侧 13 槽数 {sm[2]} ≠ 构建侧 {c['_n13']}")
                    continue
                full = full_map(len(c["_own"]), c["_base12_n"], c["_map"], c["_base13_n"])
                for i, j in full.items():
                    if i in sm[0] and sm[0][i][0] != j:
                        bad.append(f"{c['name']}: 12 槽 {i} 改写侧→{sm[0][i][0]}，构建侧→{j}")
                        break
        if bad:
            raise ValueError("改写侧与虚表重建的槽映射不一致：\n  " + "\n  ".join(bad[:40]) + (f"\n  …共 {len(bad)} 个" if len(bad) > 40 else ""))

    def emit(self, m, image):
        spec, k12, k13, remap = m.spec, self.k12, self.k13, self.remap
        stub = m.stub
        exec_va = m.va["__TEXT_EXEC"]
        fp12, fp13 = FP(k12), FP(k13)
        pairs = {**self.resolve.auto, **self.resolve.manual}

        def own_or_external(address):
            return remap(address)
        kernel_maps = getattr(self, "_kernel_maps", {})
        self._kernel_maps = kernel_maps

        def kernel_map(base12, base12_n, base13, base13_n):
            key = (base12, base13)
            if key not in kernel_maps:
                b12 = data.slot_targets(k12.kernel, base12, base12_n)
                b13 = list(struct.unpack(f"<{base13_n}Q", k13.kernel.read(base13 + 16, base13_n * 8)))
                is_io = base13 == k13.symbols["__ZTV9IOService"]
                if is_io:
                    mapping = ioservice_map(len(b12))
                else:
                    mapping = slot_pairs(b12, b13, pairs, fp12, fp13)
                    rule = ioservice_map(len(b12))                      # OSObject 派生的类：槽 <12 不变，≥12 +1（13 在 OSMetaClassBase 里插了 Dispatch）
                    clash = sum(1 for i, j in mapping.items() if rule.get(i) != j)
                    if len(b13) - len(b12) == 1 and clash <= 1:
                        mapping = rule
                from patches.lib.epitaxy.classes.rewrite_classes import fix_kept
                reg = self._ctx().reg
                name = reg.vt_name12.get(base12)
                fix_kept(name, mapping)
                if step := PORT.STEPS.get("slots", {}).get(name):
                    from patches.lib.epitaxy.classes.steps import overlay
                    overlay(name, mapping, step)
                for i in PORT.GONE_SLOTS.get(name, ()):
                    mapping.pop(i, None)
                found = reg.slot_map(name) if name else None
                for i, (j, _) in sorted(found[0].items()) if found else ():      # 这里没定的槽用类注册表的（那边还看相似度、转发桩），须夹在已定槽之间
                    below, above = (max((mapping[k] for k in mapping if k < i), default=-1), min((mapping[k] for k in mapping if k > i), default=len(b13)))
                    if i not in mapping and below < j < above:
                        mapping[i] = j
                kernel_maps[key] = (b12, b13, mapping)
                ups = [(reg.vt12(x)[1], reg.vt13(x)[1], reg.slot_map(x)[0]) for x in reg.chain(name)[1:] if reg.vt12(x) and reg.vt13(x)] if name else []
                for i, j in mapping.items():                            # 基类槽函数的 12→13 对应，顺带登记给 remap（别的地方引用同一函数时用）
                    if i < len(b12) and j < len(b13):
                        to = b13[j]
                        for old, new, slots in ups:                     # 继承来的按最早有它的那个类对：这个基类在新内核里可能自己重写了
                            if i >= len(old) or old[i] != b12[i] or i not in slots:
                                break
                            to = new[slots[i][0]]
                        if b12[i] != to:
                            self.resolve.manual.setdefault(b12[i], to)
            return kernel_maps[key]
        registry = getattr(self, "_registry", {})
        self._registry = registry
        self.cur = m
        self.ctx = f"{m.bundle.rsplit('.', 1)[-1]}:虚表"
        class_slots, meta_slots, class_notes = [], [], []
        classes = spec["classes"]
        for i, c in enumerate(classes):
            base = c["base"]
            if c["vtable"] is None:
                registry[None] = None
                mt = c["meta"]
                mb12, mb13, mmap = kernel_map(mt["base12"], mt["base12_n"], mt["base13"], mt["base13_n"])
                ms, _ = rebuild_vtable(c["_meta_own"], mb12, mb13, mmap, own_or_external)
                class_slots.append([]); meta_slots.append(ms); class_notes.append([])
                continue
            if "of" in base or "family" in base:
                p = classes[base["of"]] if "of" in base else self.family_class(base["family"])
                b12, b13 = p["_own"], registry[p["vtable"]]
                inherited = full_map(len(b12), p["_base12_n"], p["_map"], p["_base13_n"])
            else:
                b12, b13, inherited = kernel_map(base["base12"], base["base12_n"], base["base13"], base["base13_n"])
            c["_map"] = inherited
            chain = self._ctx().reg.chain(c["name"])
            gone = set().union(*(PORT.GONE_SLOTS.get(x, ()) for x in chain))
            try:
                mine = [b12[i] if PORT.STEPS and i < len(b12) and f != b12[i] and self._same_body(f, b12[i]) else f for i, f in enumerate(c["_own"])]
                slots, notes = rebuild_vtable(mine, b12, b13, inherited, own_or_external, self.guesses.setdefault(c["name"], []), gone)
            except (IndexError, ValueError) as e:
                raise ValueError(f"{m.bundle} 类 {c['name']}（基类 {base}，旧基类槽 {len(b12)}、新基类槽 {len(b13)}）虚表重建失败：{e}") from e
            if len(slots) != c["_n13"]:
                raise ValueError(f"{m.bundle}: {c['name']} 虚表重建 {len(slots)} 槽，规划是 {c['_n13']} 槽")
            for x in chain:                                                 # 新内核的基类新变成纯虚的槽
                for j, to in PORT.NEW_SLOTS.get(x, {}).items():
                    slots[j] = remap(to[1]) if isinstance(to, tuple) else self.rebase(to)
            for j, word in (m.graft["slots"].get(c["name"], {}) if m.graft else {}).items():
                if slots[j] != self.pure13:
                    raise ValueError(f"{m.bundle}: {c['name']} 新槽 {j} 不是纯虚，不该补实现")
                slots[j] = exec_va + m.graft_off + 4 * word
            pure = [(i, j) for i, j in inherited.items() if i < min(len(b12), len(c["_own"])) and j is not None and j < len(slots)
                    and c["_own"][i] != PORT.PURE12 and slots[j] == self.pure13]
            if pure:
                raise ValueError(f"{m.bundle}: {c['name']} 这些虚函数旧内核有实现、新内核是纯虚，补进 GRAFTS：{pure}")
            if PORT.PURE12 not in c["_own"] and len(c["_own"]) >= len(b12) and self.pure13 in slots:      # 旧内核里能建对象的类，调到就 panic（旧表短了的是抽象类）
                raise ValueError(f"{m.bundle}: {c['name']} 还有纯虚函数没人实现，补进 NEW_SLOTS：{[j for j, f in enumerate(slots) if f == self.pure13]}")
            registry[c["vtable"]] = slots
            class_slots.append(slots)
            class_notes.append(notes)
            mt = c["meta"]
            mb12, mb13, mmap = kernel_map(mt["base12"], mt["base12_n"], mt["base13"], mt["base13_n"])
            ms, _ = rebuild_vtable(c["_meta_own"], mb12, mb13, mmap, own_or_external)
            meta_slots.append(ms)
        self.ctx = f"{m.bundle.rsplit('.', 1)[-1]}:代码"
        pool = bytearray(m.exec_size - m.pool_off)
        pool_used = [0]

        def adr_far(old_pc, pc, target, rd):
            # 远 adr 不能用字面量池：池里的指针要登记 KASLR，内核会在启动时写它，而 __PLK_TEXT_EXEC 是只读的（上机 panic）。
            # 改成跳板：原处 b 跳板；跳板 adrp+add 出目标（位置无关，不用滑动）再 b 回 pc+4。
            n = pool_used[0]
            pool_used[0] += 1
            stub_va = exec_va + m.pool_off + 16 * n
            page = ((target >> 12) - (stub_va >> 12)) & 0x1fffff
            struct.pack_into("<III", pool, 16 * n,
                             0x90000000 | ((page & 3) << 29) | ((page >> 2) << 5) | rd,
                             0x91000000 | ((target & 0xfff) << 10) | (rd << 5) | rd,
                             0x14000000 | (((pc + 4 - (stub_va + 8)) // 4) & 0x3ffffff))
            return 0x14000000 | (((stub_va - pc) // 4) & 0x3ffffff)
        m.slide_pool = []
        if self._scout:
            self._keep_maps()
            return self._scout(m)
        code, planned = self._rewrite_code(m)
        relocated, refs = relocate_code(code, stub.code, remap, adr_far)
        for a, w in planned.items():                                     # 改写过的字不该再被重定位碰到
            if struct.unpack_from("<I", relocated, a - stub.code)[0] != w:
                raise ValueError(f"{m.bundle}: 偏移改写过的 {a:#x} 又被代码重定位改了")
        relocated = bytearray(relocated)
        self._vtable_direct(m, code, relocated)
        self._secondary_vptr(m, code, relocated)
        for pc, to in getattr(m, "direct_calls", {}).items():               # 虚调用改直接调用：blr/br → bl/b
            at = pc - stub.code
            word = struct.unpack_from("<I", relocated, at)[0]
            if word & 0xffdffc1f != 0xd61f0000:
                raise ValueError(f"{pc:#x}: 要改成直接调用的不是 blr/br")
            target = remap(to[1]) if isinstance(to, tuple) else self.rebase(to)
            struct.pack_into("<I", relocated, at, (isa.bl if word & 0x200000 else isa.b)(exec_va + at, target))
        for i, (pc, words) in enumerate(self.tramps.get(m.bundle, [])):      # 偏移放不进原指令的改写：原处 b 跳板，跳板里放替代序列再 b 回 pc+4
            at = pc - stub.code
            stub_va = exec_va + m.tramp_off + 32 * i
            if len(words) > 7:
                raise ValueError(f"{m.bundle}: {pc:#x} 的改写跳板 {len(words)} 条指令放不下")
            seq = list(words) + [0xd503201f] * (7 - len(words))
            seq.append(0x14000000 | (((exec_va + at + 4 - (stub_va + 28)) // 4) & 0x3ffffff))
            struct.pack_into("<8I", pool, m.tramp_off - m.pool_off + 32 * i, *seq)
            struct.pack_into("<I", relocated, at, 0x14000000 | (((stub_va - (exec_va + at)) // 4) & 0x3ffffff))
        if m.graft:
            at = m.graft_off - m.pool_off
            struct.pack_into(f"<{len(m.graft['words'])}I", pool, at, *m.graft["words"])
            for i, target in m.graft["calls"].items():
                struct.pack_into("<I", pool, at + 4 * i, isa.bl(exec_va + m.graft_off + 4 * i, remap(target)))
        if m.has_noop:
            struct.pack_into("<II", pool, m.noop_off - m.pool_off, 0x52800000, 0xd65f03c0)    # mov w0,#0; ret
        self._hooks(m, relocated)
        embeds = []
        for c, cs in zip(classes, class_slots):
            table = c["vtable"] is not None and self._embed(m, c, cs, remap)
            if not table:
                continue
            at, heads, rows = m.va["__DATA_CONST"] + c["_class_off"] + c["_embed_at"], [], []
            for offset, row in table:
                heads.append((offset, at + 16))
                rows.append((at, offset, row))
                at += 16 + 8 * len(row)
            embeds += rows
            self._fill_interfaces(m, c, heads, relocated)
        for at, raw in m.extra_code.items():
            off = at - exec_va - m.pool_off
            pool[off:off + len(raw)] = raw
        relocated = (bytes(relocated).ljust(m.pool_off, b"\0") + bytes(pool)).ljust(m.exec_size, b"\0")
        text = bytearray(m.text_size)
        for lo, hi, new in m.span_ro:
            raw = self._patch_object(m, lo, self._read(lo, hi))
            text[new - m.va["__TEXT"]:new - m.va["__TEXT"] + len(raw)] = raw
        for old, raw in m.string_bytes.items():
            at = m.string_va[old] - m.va["__TEXT"]
            text[at:at + len(raw)] = raw
        dc = bytearray(m.dc_size)
        slide = []
        short = m.bundle.rsplit(".", 1)[-1]
        for i, old in enumerate(m.got):
            self.ctx = f"{short}:GOT槽 {old:#x}"
            override = spec.get("got13", {}).get(old)
            if override is not None and self._in_stripped(override):      # datamap 按类名对到了被剥掉的 13 原版（如 ApplePMGR 的元类对象）：改用本家族自己的
                override = None
            struct.pack_into("<Q", dc, m.dc_got_off + 8 * i, override if override is not None else remap(spec["got"][old]))
            slide.append(m.va["__DATA_CONST"] + m.dc_got_off + 8 * i)
        self.ctx = f"{short}:__mod_init_func"
        for i, old in enumerate(spec["init"]):
            struct.pack_into("<Q", dc, m.dc_init_off + 8 * i, remap(old)); slide.append(m.va["__DATA_CONST"] + m.dc_init_off + 8 * i)
        self.ctx = f"{short}:__mod_term_func"
        for i, old in enumerate(spec["term"]):
            struct.pack_into("<Q", dc, m.dc_term_off + 8 * i, remap(old)); slide.append(m.va["__DATA_CONST"] + m.dc_term_off + 8 * i)
        for c, cs, ms in zip(classes, class_slots, meta_slots):
            self.ctx = f"{short}:类虚表 {c['name']}"
            for off, slots in ((c["_class_off"], cs), (c["_meta_off"], ms)):
                struct.pack_into(f"<{len(slots)}Q", dc, off + 16, *slots)
                slide += [m.va["__DATA_CONST"] + off + 16 + 8 * i for i in range(len(slots))]
            at = c["_class_off"] + 16 + 8 * len(cs)
            for top, targets in c.get("_sec", []):
                struct.pack_into("<QQ", dc, at, top, 0)
                at += 16
                for t in targets:
                    struct.pack_into("<Q", dc, at, remap(t)); slide.append(m.va["__DATA_CONST"] + at); at += 8
        for at, offset, row in embeds:
            struct.pack_into(f"<{2 + len(row)}Q", dc, at - m.va["__DATA_CONST"], (1 << 64) - offset, 0, *row)
            slide += [at + 16 + 8 * i for i in range(len(row))]
        dat = bytearray(m.data_size)

        def copy_object(lo, hi, buffer, buffer_va, new):
            self.ctx = f"{m.bundle.rsplit('.', 1)[-1]}:对象 {lo:#x}+{hi - lo:#x}"
            raw = self._patch_object(m, lo, self._read(lo, hi))
            for off in range(0, hi - lo, 8):
                if lo + off in self.pointers:
                    value = va_of(struct.unpack_from("<Q", raw, off)[0])
                    vt = next((vt for vt, n in m.abstract.items() if vt + 16 <= lo + off < vt + 16 + 8 * n), None)
                    struct.pack_into("<Q", raw, off, remap(value) if vt is None else self._abstract_slot(vt, (lo + off - vt - 16) // 8, value, remap))
                    slide.append(new + off)
            at = new - buffer_va
            buffer[at:at + len(raw)] = raw
        for lo, hi, new in m.span_ptr:
            copy_object(lo, hi, dc, m.va["__DATA_CONST"], new)
        for lo, hi, new in m.span_data:
            copy_object(lo, hi, dat, m.va["__DATA"], new)
        kmod = bytearray(KMOD_INFO_SIZE)
        struct.pack_into("<QIi", kmod, 0, 0, 1, -1)
        kmod[0x10:0x10 + len(m.new_id)] = m.new_id.encode()
        kmod[0x50:0x50 + len(spec["kmod_version"])] = spec["kmod_version"].encode()
        struct.pack_into("<I", kmod, 0x90, 0xffffffff)
        struct.pack_into("<Q", kmod, 0x9c, m.va["__TEXT"])
        struct.pack_into("<Q", kmod, 0xa4, m.text_size + m.exec_size + m.dc_size + m.data_size)
        struct.pack_into("<QQ", kmod, 0xb4, *(m.va["__TEXT_EXEC"] + m.noop_off if spec[key] is None else remap(spec[key]) for key in ("kmod_start", "kmod_stop")))   # 虚拟 kext：没有起止函数，用自己代码末尾的 mov w0,#0; ret
        dat[0:KMOD_INFO_SIZE] = kmod
        slide += [m.va["__DATA"] + 0xb4, m.va["__DATA"] + 0xbc]
        sections = {
            "__TEXT": {"__const": (m.va["__TEXT"] + m.ro_off, m.cstring_off - m.ro_off),
                       "__cstring": (m.va["__TEXT"] + m.cstring_off, m.cstring_size)},
            "__TEXT_EXEC": {"__text": (exec_va, len(m.code))},
            "__DATA_CONST": {"__got": (m.va["__DATA_CONST"], 8 * len(m.got)),
                             "__mod_init_func": (m.va["__DATA_CONST"] + m.dc_init_off, 8 * len(spec["init"])),
                             "__mod_term_func": (m.va["__DATA_CONST"] + m.dc_term_off, 8 * len(spec["term"])),
                             "__const": (m.va["__DATA_CONST"] + m.dc_ptr_off, m.dc_size - m.dc_ptr_off)},
            "__DATA": {"__data": (m.va["__DATA"], KMOD_INFO_SIZE), "__common": (m.va["__DATA"] + KMOD_INFO_SIZE, m.common_size)},
        }
        pieces = {n: dict(va=m.va[n], size=s, fo=self.target.offset(m.va[n], s), sections=sections[n]) for n, s in (
            ("__TEXT", m.text_size), ("__TEXT_EXEC", m.exec_size), ("__DATA_CONST", m.dc_size), ("__DATA", m.data_size))}
        uuid = hashlib.sha1(m.new_id.encode() + m.code).digest()[:16]
        header = make_header(k13, TEMPLATE, pieces, uuid)
        if len(header) > m.ro_off:
            raise ValueError(f"{m.bundle}: 头比 TEXT 里留给它的空间大")
        text[0:len(header)] = header
        buffers = {"__TEXT": text, "__TEXT_EXEC": bytearray(relocated), "__DATA_CONST": dc, "__DATA": dat}
        for name, piece in pieces.items():
            image[piece["fo"]:piece["fo"] + piece["size"]] = buffers[name]
        slide += m.slide_pool
        m.slide, m.pieces, m.refs, m.class_notes = slide, pieces, refs, class_notes

    def _patch_object(self, m, lo, raw):
        """搬来的数据对象：虚成员函数指针表换成 13 的虚表偏移（METHOD_TABLES），再套 DATA_EDITS。"""
        raw = bytearray(raw)
        rows = {t + 48 * i: name for t, (name, n) in PORT.METHOD_TABLES.items() for i in range(n)}
        for off in range(0, len(raw) - 47, 8):
            obj, fn, adj, kind, count0, _ = struct.unpack_from("<6Q", raw, off)
            name = rows.get(lo + off)
            if name is None:
                if obj == 0 and adj == 1 and 0 < fn < 0x4000 and fn % 8 == 0 and kind < 8 and (count0 < 0x10000 or count0 == 0xffffffff):
                    raise ValueError(f"{m.bundle}: {lo + off:#x} 像虚成员函数指针表（虚表偏移 {fn:#x}），没登记到 METHOD_TABLES")
                continue
            if obj or adj != 1 or fn % 8:
                raise ValueError(f"{m.bundle}: {lo + off:#x} 不是虚成员函数指针项")
            c = next(c for c in m.spec["classes"] if c["name"] == name)
            slot = full_map(len(c["_own"]), c["_base12_n"], c["_map"], c["_base13_n"])[fn // 8]
            struct.pack_into("<Q", raw, off + 8, slot * 8)
            self.table_rows.add(lo + off)
        for at, (before, after) in PORT.DATA_EDITS.items():
            if lo <= at < lo + len(raw):
                if struct.unpack_from("<Q", raw, at - lo)[0] != before:
                    raise ValueError(f"{m.bundle}: {at:#x} 原值不是 {before:#x}")
                struct.pack_into("<Q", raw, at - lo, after)
                self.table_rows.add(at)
        return raw

    def _secondary_vptr(self, m, code, relocated):
        """多重继承的构造函数：adrp+add 取虚表起点，再 add x,x,#偏移 得到次级虚表槽 0 写进对象。13 的主虚表槽数变了，
        次级虚表整体后移，这个偏移要换成新布局里的位置。"""
        base_va = m.stub.code
        vts = {c["vtable"]: c for mm in self.members for c in mm.spec["classes"] if c.get("vtable") and c.get("_sec")}
        if not vts:
            return
        fixed = 0
        w = struct.unpack(f"<{len(code) // 4}I", code[:len(code) // 4 * 4])
        for i, x in enumerate(w):
            if (x & 0x9f000000) != 0x90000000:
                continue
            rd = x & 31
            imm = ((x >> 5) & 0x7ffff) << 2 | ((x >> 29) & 3)
            if imm & 0x100000:
                imm -= 0x200000
            page = ((base_va + 4 * i) & ~0xfff) + (imm << 12)
            for j in range(i + 1, min(i + 8, len(w))):
                y = w[j]
                if not ((y & 0xffc00000) == 0x91000000 and (y >> 5) & 31 == rd and y & 31 == rd):
                    if y & 31 == rd:
                        break
                    continue
                c = vts.get(page + ((y >> 10) & 0xfff))
                if c is not None:
                    for t in range(j + 1, min(j + 24, len(w))):
                        z = w[t]
                        if (z & 0xffc00000) == 0x91000000 and (z >> 5) & 31 == rd:
                            old = (z >> 10) & 0xfff
                            if old in c["_sec_old"]:
                                new = c["_sec_new"][c["_sec_old"].index(old)]
                                if new > 0xfff:
                                    raise ValueError(f"{m.bundle}: {c['name']} 次级虚表偏移 {new:#x} 放不进 add 立即数")
                                at = 4 * t
                                struct.pack_into("<I", relocated, at, (z & ~(0xfff << 10)) | (new << 10))
                                fixed += 1
                        if _writes_or_branches(z, rd):
                            break
                break
        self.rewrite_report.setdefault(m.bundle, {})["secondary_vptr_fixed"] = fixed
        if fixed:
            print(f"    {m.bundle}: 次级虚表指针改写 {fixed} 处")

    def _vtable_direct(self, m, code, relocated):
        """编译器把已知类的虚调用去虚化成 adrp+add(虚表地址)+ldr x,[x,#槽偏移]（直接读本类虚表）。12→13 虚表槽下标变了
        （基类槽映射、OSMetaClassBase 多一槽），ldr 的偏移要跟着换成 13 的槽；虚表本体搬迁后基址已由 relocate_code 指对。"""
        base_va = m.stub.code
        vts = {c["vtable"]: c for mm in self.members for c in mm.spec["classes"] if c.get("vtable")}
        kept = self._ctx().reg.vt_name12
        w = struct.unpack(f"<{len(code) // 4}I", code[:len(code) // 4 * 4])
        reads = {}                                                       # 指令下标 → (虚表基址, 指令字, 偏移)
        for i, x in enumerate(w):
            if (x & 0x9f000000) != 0x90000000:
                continue
            rd = x & 31
            imm = ((x >> 5) & 0x7ffff) << 2 | ((x >> 29) & 3)
            if imm & 0x100000:
                imm -= 0x200000
            page = ((base_va + 4 * i) & ~0xfff) + (imm << 12)
            for j in range(i + 1, min(i + 8, len(w))):
                y = w[j]
                if (y & 0xffc00000) == 0x91000000 and (y >> 5) & 31 == rd:
                    base = page + ((y >> 10) & 0xfff)
                    if any(base - k in vts or base - k in kept for k in (0, 8, 16)):
                        for t, z, off, extra in self._vtable_reads(m, w, base_va, j + 1, y & 31):
                            if reads.setdefault(t, (base + extra, z, off)) != (base + extra, z, off):
                                raise ValueError(f"{m.bundle}: {base_va + 4 * t:#x} 两条路径读的不是同一张虚表")
                    if y & 31 == rd:
                        break
                elif y & 31 == rd and (y & 0xffc00000) != 0x91000000:
                    break
        fixed = 0
        for t, (base, z, off) in sorted(reads.items()):
            if not any(vt <= base <= vt + 16 for vt in vts):
                fixed += self._kept_direct(relocated, base_va, t, z, base, off)
            for vt, c in vts.items():
                if not (vt <= base <= vt + 16) or base + off - vt < 16 or base + off - vt >= 16 + 8 * len(c["_own"]):
                    continue
                if "_map" not in c:
                    raise ValueError(f"{m.bundle}: {base_va + 4 * t:#x} 直接读 {c['name']} 的虚表，但该类还没建虚表映射")
                s12 = (base + off - vt - 16) // 8
                if s12 < c["_base12_n"]:
                    if s12 in c["_map"]:
                        s13 = c["_map"][s12]
                    else:                                                  # 基类映射里没有：和 rebuild_vtable 的覆盖槽同一规则
                        s13 = place_slot(c["_map"], s12, c["_n13"])
                        mine = base_va <= c["_own"][s12] < base_va + len(code)
                        if s13 is None and mine:                           # 槽删了，里面是驱动自己的函数：直接取函数地址
                            struct.pack_into("<I", relocated, 4 * t, isa.adr(m.va["__TEXT_EXEC"] + 4 * t, self.remap(c["_own"][s12]), z & 31))
                            fixed += 1
                            continue
                        if s13 is None:
                            raise ValueError(f"{m.bundle}: {base_va + 4 * t:#x} 直接读 {c['name']} 虚表槽 {s12}，新内核里这个槽已删")
                        self.guesses.setdefault(c["name"], []).append(f"直接读虚表槽 {s12}→{s13}（{base_va + 4 * t:#x}）")
                    if not 0 <= s13 < c["_n13"]:
                        raise ValueError(f"{m.bundle}: {base_va + 4 * t:#x} 读 {c['name']} 虚表槽 {s12}→{s13} 超出新虚表（{c['_n13']} 槽）")
                else:
                    s13 = c["_base13_n"] + s12 - c["_base12_n"]
                new_off = 16 + 8 * s13 - (base - vt)
                if new_off < 0 or new_off // 8 > 0xfff or new_off % 8:
                    raise ValueError(f"{m.bundle}: {base_va + 4 * t:#x} 直接读虚表的新偏移 {new_off:#x} 编码不了")
                if new_off != off:
                    word = struct.unpack_from("<I", relocated, 4 * t)[0]
                    struct.pack_into("<I", relocated, 4 * t, (word & ~(0xfff << 10)) | ((new_off // 8) << 10))
                    fixed += 1
        self.rewrite_report.setdefault(m.bundle, {})["vtable_direct_fixed"] = fixed

    def _vtable_reads(self, m, w, base_va, start, reg):
        """reg 里是虚表地址：从 start 起沿控制流跟到它被改写为止，给出每条经它读槽的 ldr（下标, 指令字, 偏移, 附加偏移）。
        编译器常把父类虚表留在 x19..x28 里跨函数调用、跨分支反复用（start 的失败分支再调父类 stop）。"""
        import capstone
        md = getattr(self, "_md", None)
        if md is None:
            md = self._md = capstone.Cs(capstone.CS_ARCH_ARM64, 0)
            md.detail = True
        names = lambda ins: {ins.reg_name(r).replace("w", "x", 1) for r in ins.regs_access()[1]}
        out, seen, work = [], set(), [(start, reg, 0)]
        while work:
            t, r, extra = work.pop()
            while 0 <= t < len(w) and (t, r) not in seen:
                seen.add((t, r))
                z = w[t]
                if (z & 0xffc00000) == 0xf9400000 and (z >> 5) & 31 == r:
                    out.append((t, z, ((z >> 10) & 0xfff) * 8, extra))
                elif (z & 0x3b000000) in (0x39000000, 0x38000000, 0x29000000, 0x28000000) and (z >> 5) & 31 == r and r != 31:
                    raise ValueError(f"{m.bundle}: {base_va + 4 * t:#x} 用别的寻址形式读虚表，引擎不会改")
                elif (z & 0xffe0ffe0) == 0xaa0003e0 and (z >> 16) & 31 == r and z & 31 != r:
                    work.append((t + 1, z & 31, extra))                   # mov 出去的别名
                if (z & 0xfc000000) == 0x14000000:                        # b
                    d = z & 0x3ffffff
                    t += d - (1 << 26) if d & (1 << 25) else d
                    continue
                if (z & 0xfc000000) == 0x94000000 or (z & 0xfffffc1f) == 0xd63f0000:      # bl / blr：只有 x19..x28 保得住
                    if r < 19:
                        break
                    t += 1
                    continue
                if (z & 0xfe000000) == 0xd6000000 or (z & 0xffe0001f) == 0xd4200000:      # br / ret / brk
                    break
                if (z & 0xff000010) == 0x54000000 or (z & 0x7e000000) == 0x34000000:      # b.cond / cbz / cbnz
                    d = (z >> 5) & 0x7ffff
                    work.append((t + (d - (1 << 19) if d & (1 << 18) else d), r, extra))
                elif (z & 0x7e000000) == 0x36000000:                                      # tbz / tbnz
                    d = (z >> 5) & 0x3fff
                    work.append((t + (d - (1 << 14) if d & (1 << 13) else d), r, extra))
                else:
                    ins = next(md.disasm(struct.pack("<I", z), base_va + 4 * t), None)
                    if ins is None or f"x{r}" in names(ins):
                        break
                t += 1
        return out

    def _kept_direct(self, relocated, base_va, t, z, base, off):
        """直接读保留类（13 里同名原版，如 IORegistryEntry）虚表的槽：槽下标按该类 12→13 槽映射换。
        返回改了几条（0/1）。"""
        reg = self._ctx().reg
        start = base if base in reg.vt_name12 else base - 16 if base - 16 in reg.vt_name12 else None
        if start is None:
            return 0
        name = reg.vt_name12[start]
        if reg.ported(name):
            return 0
        m = reg.slot_map(name)
        s12 = (base + off - start - 16) // 8
        if not m or s12 < 0 or off < base - start + 16 - 16 or base + off - start < 16:
            return 0
        mapping, n12, n13, _ = m
        if s12 in mapping:
            s13 = mapping[s12][0]
        elif s12 < n12 and mapping:
            near = min(mapping, key=lambda k: abs(k - s12))
            s13 = s12 + mapping[near][0] - near
            self.guesses.setdefault(name, []).append(f"直接读保留类虚表槽 {s12}→{s13}（{base_va + 4 * t:#x}）")
        else:
            return 0
        if not 0 <= s13 < n13:
            raise ValueError(f"{base_va + 4 * t:#x} 读 {name} 虚表槽 {s12}→{s13} 超出新虚表（{n13} 槽）")
        new_off = 16 + 8 * s13 - (base - start)
        if new_off < 0 or new_off // 8 > 0xfff or new_off % 8:
            raise ValueError(f"{base_va + 4 * t:#x} 读 {name} 虚表的新偏移 {new_off:#x} 编码不了")
        if new_off == off:
            return 0
        at = 4 * t
        word = struct.unpack_from("<I", relocated, at)[0]
        struct.pack_into("<I", relocated, at, (word & ~(0xfff << 10)) | ((new_off // 8) << 10))
        return 1

    def _ctx(self):
        if self._rewrite_ctx is None:
            from patches.lib.epitaxy.classes.rewrite import Context
            self._rewrite_ctx = Context(self.k12, self.k13)
            reg = self._rewrite_ctx.reg
            bundles = {x.bundle for x in self.members}
            reg.ported_extra |= {n for n, v in reg.info12.items() if v["owner"] in bundles}
        return self._rewrite_ctx

    def _thunk_pair(self, a12, depth=0):
        """没配对的 12 函数：先试构造函数配对；函数体只有一条 `b 目标`（C1→C2 之类的转发桩）就跟着目标走，
        目标有配对（指纹/手工/构造函数）就用目标的。"""
        got = self._ctor_pair(a12) or self._slot_pair(a12)
        if got or depth > 3:
            return got
        import capstone
        word = struct.unpack("<I", self.k12.kernel.read(a12, 4))[0]
        if (word & 0xfc000000) != 0x14000000:
            return None
        off = word & 0x3ffffff
        if off & 0x2000000:
            off -= 0x4000000
        target = a12 + 4 * off
        try:
            return self.resolve(target)
        except Unresolved:
            return self._thunk_pair(target, depth + 1)

    def _slot_pair(self, a12):
        """没配对的 12 函数若是某个保留 13 的内核/家族类的虚表槽函数：按该类 12→13 槽映射取 13 虚表对应槽的函数。
        各类（含子类继承）给出的目标必须唯一；映射把握只有 medium 时再要求骨架相似度 ≥0.4。"""
        cache = self.__dict__.setdefault("_slot_cache", {})
        if "inv" not in cache:
            reg = self._ctx().reg
            inv = {}
            for n, i in reg.info12.items():
                if reg.ported(n) or not i.get("vt") or not i.get("n"):
                    continue
                for s, f in enumerate(data.slot_targets(self.k12.kernel, i["vt"], i["n"])):
                    inv.setdefault(f, []).append((n, s))
            cache["inv"] = inv
        if a12 in cache:
            return cache[a12]
        cache[a12] = None
        from patches.lib.epitaxy.classes.calls import similarity
        reg = self._ctx().reg
        found = {}
        for n, s in cache["inv"].get(a12, ()):
            m = reg.slot_map(n)
            v13 = reg.vt13(n)
            if not m or not v13 or s not in m[0] or m[0][s][0] >= len(v13[1]):
                continue
            j, conf = m[0][s]
            found.setdefault(v13[1][j], []).append(conf)
        if len(found) != 1:
            return None
        (t13, confs), = found.items()
        if max(confs) < 2 and similarity(self.k12, self.k13, a12, t13) < 0.4:
            return None
        cache[a12] = t13
        return t13

    def _ctor_pair(self, a12):
        """12 里没有符号/指纹配对的构造函数 → 13 里同一个类的构造函数。构造函数的形状：函数头若干条内 `adrp+add(+add #0x10)`
        取到类虚表、`str x,[x0]` 写进对象；12 的虚表地址认出类名，13 里找写同一个类 13 虚表的那个函数。"""
        cache = self.__dict__.setdefault("_ctor_cache", {})
        if a12 in cache:
            return cache[a12]
        cache[a12] = None
        import capstone
        md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
        md.detail = True
        reg = self._ctx().reg
        ins = list(md.disasm(self.k12.kernel.read(a12, 24 * 4), a12))

        def vtable_written(code_ins, regs):
            """code_ins 里第一处 `str Xn,[x0]` 写的值（adrp/add 链算出来）"""
            val = {}
            for i in code_ins:
                if i.mnemonic == "adrp":
                    val[i.operands[0].reg] = i.operands[1].imm & 0xffffffffffffffff
                elif i.mnemonic == "add" and len(i.operands) == 3 and i.operands[2].type == 2 and i.operands[1].reg in val:
                    val[i.operands[0].reg] = (val[i.operands[1].reg] + i.operands[2].imm) & 0xffffffffffffffff
                elif i.mnemonic == "str" and i.operands[1].mem.base == capstone.arm64.ARM64_REG_X0 and i.operands[1].mem.disp == 0 \
                        and i.operands[0].reg in val:
                    return val[i.operands[0].reg]
            return None
        v12 = vtable_written(ins, None)
        if v12 is None:
            return None
        name = reg.vt_name12.get(v12 - 0x10) or reg.vt_name12.get(v12)
        if not name:
            return None
        v13 = reg.vt13(name)
        if not v13:
            return None
        slot0_13 = v13[0]
        bundle = reg.info12[name]["owner"]
        if bundle == "kernel" or bundle not in self.k13.kexts:
            return None
        found = []
        for va, code in self.k13.code(bundle):
            w = struct.unpack(f"<{len(code) // 4}I", code[:len(code) // 4 * 4])
            for i, x in enumerate(w):
                if (x & 0x9f000000) != 0x90000000:
                    continue
                rd = x & 31
                imm = ((x >> 5) & 0x7ffff) << 2 | ((x >> 29) & 3)
                if imm & 0x100000:
                    imm -= 0x200000
                v = ((va + 4 * i) & ~0xfff) + (imm << 12)
                j = i + 1
                while j < min(i + 4, len(w)) and (w[j] & 0xffc003e0) == (0x91000000 | (rd << 5)) and (w[j] & 31) == rd:
                    v += (w[j] >> 10) & 0xfff
                    j += 1
                if v == slot0_13 and j < len(w) and w[j] == (0xf9000000 | rd):   # str Xrd,[x0]
                    # 往上找函数头（stp x29,x30,[sp,#-16]! 或 sub sp）
                    k = i
                    while k > max(0, i - 12) and not ((w[k] & 0xffc003e0) == 0xa98003e0 or (w[k] & 0xff0003ff) == 0xd10003ff):
                        k -= 1                                                   # 函数头：任意 stp …,[sp,#-N]! 或 sub sp,sp,#N（构造函数保存的寄存器不一定是 x29/x30）
                    if (w[k] & 0xffc003e0) == 0xa98003e0 or (w[k] & 0xff0003ff) == 0xd10003ff:
                        found.append(va + 4 * k)
        if len(found) == 1:
            cache[a12] = found[0]
        elif len(found) > 1:
            # 13 里写同一张虚表的函数有好几个（C1/C2 构造、alloc 里内联的构造…）：取和 12 这个构造函数同形的。
            # 同形 = 逐条指令类别相同（bl/adrp 的相对偏移、add 立即数不比；add #imm 整条忽略，因为 12 是 add+add #0x10，13 折成一条）
            def shape(kernel, a):
                out = []
                for k in range(48):
                    x = struct.unpack("<I", kernel.read(a + 4 * k, 4))[0]
                    if (x & 0xff800000) == 0x91000000:
                        continue
                    out.append(x & 0xfc000000 if (x & 0x7c000000) == 0x14000000 else x & 0x9f00001f if (x & 0x9f000000) == 0x90000000 else x)
                    if x == 0xd65f03c0:
                        break
                return tuple(out)
            mine = shape(self.k12.kernel, a12)
            same = [a for a in found if shape(self.k13.kernel, a) == mine]
            if same and len({shape(self.k13.kernel, a) for a in same}) == 1:
                cache[a12] = min(same)
        return cache[a12]

    def _keep_maps(self):
        reg = self._ctx().reg
        for (base12, _), (b12, b13, mapping) in self._kernel_maps.items():
            name = reg.vt_name12.get(base12)
            if name and not reg.ported(name) and name not in reg.overrides:
                reg.set_kept_map(name, mapping, len(b12), len(b13), "family_build.kernel_map")

    def _analyze(self, m):
        from patches.lib.epitaxy.classes import infer, ledger
        from patches.lib.epitaxy.classes.rewrite import analyze
        store = None
        if m.bundle in self.typing:
            store = infer.FRESH[m.bundle] = dict(sorted(self.typing[m.bundle].result().items()))
        plan, eng = analyze(m.bundle, self._ctx())
        direct = self._adjust(m, plan)
        return plan, ledger.collect(plan, eng, m.bundle, self._ctx().twin(m.bundle)), direct, store

    def _adjust(self, m, plan):
        """PORT 里按目标版本人工核对的：WORDS 登记的指令盖掉引擎的结论；不再是虚函数的调用记下来，搬好后改成直接调用（返回 {调用点: 目标}）。"""
        lo, hi = m.stub.code, m.stub.code + len(m.code)
        words = {a for a in PORT.WORDS if lo <= a < hi}
        for rows in (plan, plan.unknown, plan.failures, plan.field_unknown) if words else ():
            rows[:] = [r for r in rows if (r["address"] if isinstance(r, dict) else r.address) not in words]
        direct = {}
        for u in list(plan.unknown):
            to = PORT.DIRECT.get((u.get("receiver"), (u.get("off") or 0) // 8))
            if to and u["kind"] == "vcall" and u.get("call"):
                direct[u["call"]] = to
                plan.unknown.remove(u)
        return direct

    def _words(self, m, code):
        """CODE_EDITS 之上再盖目标版本的改动（原指令按改过之后的核对）：INLINE 把没了的小函数换成那一条指令，WORDS 照登记改。"""
        base, code = m.stub.code, bytearray(code)
        word = lambda a: struct.unpack_from("<I", code, a - base)[0]
        for i, x in enumerate(struct.unpack(f"<{len(code) // 4}I", code[:len(code) // 4 * 4])) if PORT.INLINE else ():
            if x >> 26 == 0x25 and isa.branch_target(x, base + 4 * i) in PORT.INLINE:
                struct.pack_into("<I", code, 4 * i, PORT.INLINE[isa.branch_target(x, base + 4 * i)])
        for a, (old, new) in PORT.WORDS.items():
            if not base <= a < base + len(code):
                continue
            current = word(a)
            if old is not None and current != old:
                raise ValueError(f"{m.bundle}: WORDS {a:#x} 原指令是 {current:#010x}，不是登记的 {old:#010x}")
            value = new(current) if callable(new) else new
            if isinstance(value, tuple):
                self.tramps[m.bundle].append((a, list(value)))
            else:
                struct.pack_into("<I", code, a - base, value)
        return bytes(code)

    def _rewrite_code(self, m):
        """按 rewrite.analyze 的计划改 m 的 12 代码（只用 high/medium、编码成功的项）。基类槽映射先换成本引擎
        kernel_map 实际用的那份，保证调用点和重建出的虚表一致。返回 (新代码, {地址: 新指令字})。"""
        on = self.rewrite_offsets
        if not on or (on is not True and m.bundle not in on):
            return m.code, {}
        from patches.lib.epitaxy.classes.rewrite import apply
        self._keep_maps()
        plan, items, m.direct_calls, self.typed[m.bundle] = self._ahead[m.bundle].result() if m.bundle in self._ahead else self._analyze(m)
        from patches.lib.epitaxy.classes import ledger
        self.ledger = getattr(self, "ledger", {})
        self.ledger[m.bundle] = items
        use = [r for r in plan if r.confidence != "low" and r.new is not None and r.new != r.old]
        self.tramps = getattr(self, "tramps", {})
        self.tramps[m.bundle] = [(r.address, r.tramp) for r in plan if r.tramp and r.confidence != "low"]
        self.tramps[m.bundle] += PORT.CALL_ARGS.get(m.bundle, []) + enums.trampolines(m.bundle)
        self.tramps[m.bundle] = [t for t in self.tramps[m.bundle] if t[0] not in PORT.WORDS]      # 目标版本登记的改法优先
        code, n = apply(use, m.code, m.stub.code)
        read12 = lambda va: struct.unpack_from("<I", m.code, va - m.stub.code)[0]
        if edits := {**PORT.CODE_EDITS.get(m.bundle, {}), **enums.edits(m.bundle, read12)}:
            code = bytearray(code)
            for address, (before, after) in edits.items():
                at = address - m.stub.code
                if struct.unpack_from("<I", code, at)[0] != before:
                    raise ValueError(f"CODE_EDITS {address:#x}: 原指令是 {struct.unpack_from('<I', code, at)[0]:#x}，不是登记的 {before:#x}")
                struct.pack_into("<I", code, at, after)
            code = bytes(code)
        code = self._words(m, code)
        if len(self.tramps[m.bundle]) > m.tramp_max:
            raise ValueError(f"{m.bundle}: 改写跳板 {len(self.tramps[m.bundle])} 个，超过上限 {m.tramp_max}")
        kinds = {}
        for r in use:
            kinds[r.kind] = kinds.get(r.kind, 0) + 1
        guessed = sum(1 for r in plan if r.basis.startswith("猜测"))
        print(f"    {m.bundle}: 改写 {len(use)}（其中猜测 {guessed}）；未能改写 unknown {len(plan.unknown)}、字段未知 {len(plan.field_unknown)}、跳板 {len(self.tramps[m.bundle])}、失败 {len(plan.failures)}")
        print(f"      账本：{ledger.summary(self.ledger[m.bundle])}")
        self.open_items = getattr(self, "open_items", []) + [f"{m.bundle}：{x}" for x in ledger.open_items(self.ledger[m.bundle])]
        if plan.failures:
            detail = [f"{f['address']:#x} {f['reason']}" if isinstance(f, dict) else f"{f.address:#x} {f.basis} {f.detail}"
                      for f in plan.failures]
            raise ValueError(f"{m.bundle}: {len(plan.failures)} 处该改又改不了：{detail[:8]}")
        self.rewrite_report[m.bundle] = dict(
            applied=n, by_kind=kinds, skipped_low=sum(1 for r in plan if r.confidence == "low" and r.new != r.old),
            unknown=len(plan.unknown), field_unknown=len(plan.field_unknown), failures=len(plan.failures), stats=plan.stats)
        return code, {r.address: r.new for r in use}

    # ---- plist 与产物
    def _plist_info(self, m):
        info = copy.deepcopy({k: v for k, v in self.k12.kexts[m.bundle].items() if k in (
            "CFBundleIdentifier", "CFBundleName", "CFBundleVersion", "CFBundlePackageType", "CFBundleExecutable",
            "CFBundleShortVersionString", "OSBundleCompatibleVersion", "IOKitPersonalities")})
        rename = m.spec.get("rename", {})
        ids = {**self.rename_bundles, m.bundle: m.new_id}

        def walk(value):
            if isinstance(value, dict):
                return {k: walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            if isinstance(value, str):
                return ids.get(value, rename.get(value, value))
            return value
        info = walk(info)
        info["CFBundleIdentifier"] = m.new_id
        for name, extra in PORT.ADDED_PROPERTIES.get(m.bundle, {}).items():
            info["IOKitPersonalities"][name].update(extra)
        # 12 的 plist 没有 OSBundleCompatibleVersion：被别的 kext 当库依赖时 OSKext 判"版本不兼容"，加载失败（上机 0xdc00800e）
        info.setdefault("OSBundleCompatibleVersion", "0.0.1")
        # 声明依赖 com.apple.kpi.private 的 kext 必须像 Apple 的：bundle id 以 com.apple. 开头，且带版权串（OSKext::resolveDependencies 检查，上机 0xdc00800e）
        info["CFBundleGetInfoString"] = "Copyright © 2014 Apple Inc. All rights reserved."
        info["NSHumanReadableCopyright"] = "Copyright © 2014 Apple. All rights reserved."
        libs = dict(KPI_LIBS)
        for dep in sorted(self.deps.get(m.bundle, set()) | set(m.spec.get("depends", []))):
            member = next((x for x in self.members if x.bundle == dep), None)
            if member is not None:
                # 成员之间只留"依赖排在前面"的边：基类 kext 不能反过来依赖子类（PMGR.A7 ↔ S5L8960XPMGR 成环，解析依赖失败）
                if self.members.index(member) < self.members.index(m):
                    libs[member.new_id] = self.k12.kexts[dep]["CFBundleVersion"]
            elif dep in self.k13.kexts and "CFBundleVersion" in self.k13.kexts[dep]:
                libs[dep] = self.k13.kexts[dep]["CFBundleVersion"]
        info["OSBundleLibraries"] = libs
        info["OSBundleRequired"] = "Root"
        info["_PrelinkExecutableLoadAddr"] = m.va["__TEXT"]
        info["_PrelinkExecutableSourceAddr"] = m.va["__TEXT"]
        info["_PrelinkExecutableSize"] = m.text_size
        info["_PrelinkKmodInfo"] = m.va["__DATA"]
        info["_PrelinkBundlePath"] = f"/System/Library/Extensions/{info['CFBundleExecutable']}.kext"
        info["_PrelinkExecutableRelativePath"] = info["CFBundleExecutable"]
        if m.bundle in PORT.NO_MATCH:
            info["IOKitPersonalities"] = {}
            info.pop("OSBundleRequired", None)
        return info

    def _is_noop(self, address):
        if address in PORT.NOOP_ADDRESSES:
            return True
        if self._owner_ranges is None:
            from patches.lib.epitaxy.classes import inventory
            self._owner_ranges = inventory.owner_table(self.k12)
        from patches.lib.epitaxy.classes import inventory
        return inventory.owner(self._owner_ranges, address) in PORT.NOOP_OWNERS

    def finish(self, image):
        current = image
        now = lambda: Kernel(self.out, bytes(current))
        if self.strip:
            strip_kexts(now(), current, [b for b in self.strip if b in self.target.kexts])      # 底座可能已经提前剥过
        target = now()
        xml = emit.with_slots(target, [slot for m in self.members for slot in m.slide])
        for m in self.members:
            xml = emit.insert_entries(xml, emit.encode_entry(self._plist_info(m), True))
        emit.store_plist(target, current, xml)
        for old_name, extra in PORT.NAME_MATCH_ALIASES:                       # 13 原版 kext 的匹配名补上 A7 的节点名（不动 DT）
            add_name_match(now(), current, old_name, extra)
        if PORT.PERSONALITIES:
            source = Kernel(PORT.PERSONALITY_SOURCE) if PORT.PERSONALITY_SOURCE else self.k12
            import_personalities(source, now(), current, {m.bundle for m in self.members})
        names = "+".join(m.bundle.rsplit(".", 1)[-1] for m in self.members)
        name = f"kernelcache.{names if len(names) <= 120 else 'ported'}.raw"
        out = self.out / name
        out.write_bytes(current)
        self.audit = dict(base_moved=self.moved_base, guessed_slots={n: g for n, g in self.guesses.items() if g}, members=[dict(bundle=m.bundle, id=m.new_id, layout={n: dict(va=hex(p["va"]), size=hex(p["size"]))
                                                                      for n, p in m.pieces.items()},
                                        slide_slots=len(m.slide), code_references=len(m.refs)) for m in self.members])
        self.audit["ctor_paired"] = {hex(a): hex(b) for a, b in sorted(self.ctor_paired.items())}
        self.audit["ledger"] = getattr(self, "ledger", {})
        self.audit["noop_stubbed"] = {hex(a): n for a, n in sorted(self.noop_hits.items())}
        if self.rewrite_offsets:
            self.audit["offset_rewrites"] = self.rewrite_report
        (self.out / "audit.json").write_text(json.dumps(self.audit, indent=2) + "\n")
        return out


def add_name_match(j, data, old_name, extra):
    """把 prelink 信息里唯一的 `<string>old_name</string>`（IONameMatch 值）换成 [old_name, extra] 数组。"""
    xml = j.xml
    old = b"<string>" + old_name.encode() + b"</string>"
    if xml.count(old) != 1:
        raise ValueError(f"prelink 信息里 {old_name} 出现 {xml.count(old)} 次，不能唯一定位")
    new = b"<array><string>" + old_name.encode() + b"</string><string>" + extra.encode() + b"</string></array>"
    pi = next(s for s in j.segs if s["name"] == "__PRELINK_INFO")
    xml = xml.replace(old, new)
    if len(xml) > pi["fs"]:
        raise ValueError("prelink plist 超出段大小")
    data[pi["fo"]:pi["fo"] + pi["fs"]] = xml.ljust(pi["fs"], b"\0")


def _name_match(personality):
    names = personality.get("IONameMatch", [])
    return {names} if isinstance(names, str) else set(names)


def _plain_plist(value):
    """不带 ID/IDREF 的内核 plist 写法。"""
    from xml.sax.saxutils import escape
    if isinstance(value, bool):
        return "<true/>" if value else "<false/>"
    if isinstance(value, int):
        return f'<integer size="64">{value:#x}</integer>'
    if isinstance(value, str):
        return f"<string>{escape(value)}</string>"
    if isinstance(value, dict):
        return "<dict>" + "".join(f"<key>{escape(k)}</key>{_plain_plist(v)}" for k, v in value.items()) + "</dict>"
    if isinstance(value, list):
        return "<array>" + "".join(map(_plain_plist, value)) + "</array>"
    raise ValueError(f"personality 里有不支持的类型 {type(value).__name__}")


def import_personalities(k12, j, data, members):
    """驱动代码 13 里现成、只差机型配置的 personality（12 里常是没有代码的 kext，如 AppleMultitouchSPIC1F15 的 multi-touch,j72）：
    挂到 13 里同 IOClass、同代码 bundle 的那条旁边。12 的内核只服务这一族机型，按节点名没人认领的都要。"""
    from patches.lib.epitaxy.emit import _array_bounds, encode_entry
    have, hosts = set(), {}
    for entry in j.kexts.values():
        for name, p in entry.get("IOKitPersonalities", {}).items():
            have |= _name_match(p)
            hosts.setdefault((p.get("IOClass"), p.get("CFBundleIdentifier"), p.get("IOProviderClass")), name)
    xml, done = j.xml, []
    for bundle, entry in sorted(k12.kexts.items()):
        if bundle in members:
            continue
        for name, p in entry.get("IOKitPersonalities", {}).items():
            host = hosts.get((p.get("IOClass"), p.get("CFBundleIdentifier"), p.get("IOProviderClass")))
            if host is None and PORT.STEPS and "_PrelinkKmodInfo" not in entry and p.get("CFBundleIdentifier") in j.kexts and not _name_match(p) & have:
                at = _array_bounds(xml)[1]                                       # 代码在、同类配置一条都没有：没有代码的那个 kext 整条搬
                # ModuleIndex 是合并内核（12）的 kmod 表下标；底座没有这张表，留着 OSKext 会读空指针（J72 14 上机 panic）。
                # 搬过来的条目没有代码，也不能声明可执行文件：声明了 OSKext 就去读它的 kmod_info（J72 17 上机 panic）
                drop = ("ModuleIndex", "CFBundleExecutable", "_PrelinkExecutableRelativePath")
                xml = xml[:at] + encode_entry({k: v for k, v in entry.items() if k not in drop}, compact=True) + xml[at:]
                done.append((bundle, name, bundle))
                print(f"    搬入没有代码的 {bundle}（{name}）")
                break
            if host is None or not _name_match(p) or _name_match(p) & have:
                continue
            anchor = f"<key>{host}</key><dict".encode()
            if xml.count(anchor) != 1:
                raise ValueError(f"prelink 信息里 personality {host} 出现 {xml.count(anchor)} 次，不能唯一定位")
            xml = xml.replace(anchor, f"<key>{name}</key>{_plain_plist(p)}".encode() + anchor)
            done.append((bundle, name, host))
            print(f"    搬入 personality {name}（{bundle}）→ {host} 旁")
    pi = next(s for s in j.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) > pi["fs"]:
        raise ValueError("prelink plist 超出段大小")
    data[pi["fo"]:pi["fo"] + pi["fs"]] = xml.ljust(pi["fs"], b"\0")
    return done


def strip_kexts(j, data, ids):
    """从 __PRELINK_INFO 的 _PrelinkInfoDictionary 里删掉这些 bundle id 的条目（可执行体留在 __PRELINK_TEXT 里成死数据，不再被加载）。
    plist 里共享元素用 ID/IDREF：被删条目里定义、别处还在引用的元素，把定义搬到第一处引用的位置。"""
    import copy
    import re
    import xml.etree.ElementTree as ET
    xml = j.xml
    lo, hi = xml.find(b"<dict>"), xml.rfind(b"</dict>") + 7
    root = ET.fromstring(xml[lo:hi])
    defs = {e.attrib["ID"]: e for e in root.iter() if "ID" in e.attrib}

    def text(e):
        return text(defs[e.attrib["IDREF"]]) if "IDREF" in e.attrib else (e.text or "")
    kids = list(root)
    array = next(kids[i + 1] for i in range(0, len(kids), 2) if text(kids[i]) == "_PrelinkInfoDictionary")
    found = set()
    for entry in list(array):
        body = defs[entry.attrib["IDREF"]] if "IDREF" in entry.attrib else entry
        pairs = list(body)
        name = next((text(pairs[i + 1]) for i in range(0, len(pairs), 2) if text(pairs[i]) == "CFBundleIdentifier"), None)
        if name in ids:
            array.remove(entry)
            found.add(name)
    if set(ids) - found:
        raise ValueError(f"prelink 信息里没有这些要剥的 kext：{sorted(set(ids) - found)}")
    while True:
        seen, dangling = set(), None
        for e in root.iter():
            if "ID" in e.attrib:
                seen.add(e.attrib["ID"])
            elif "IDREF" in e.attrib and e.attrib["IDREF"] not in seen:
                dangling = e
                break
        if dangling is None:
            break
        parent = next(p for p in root.iter() if dangling in list(p))
        parent[list(parent).index(dangling)] = copy.deepcopy(defs[dangling.attrib["IDREF"]])
    new = ET.tostring(root, encoding="unicode").encode()
    # ET 的空元素写法 OSUnserializeXML 不认（上机 "syntax error near line 1"）：改回原文的 <dict></dict> 与 <true/>
    new = re.sub(rb"<(dict|array|string|data)((?: ID=\"\d+\")?(?: size=\"\d+\")?) />", rb"<\1\2></\1>", new).replace(b" />", b"/>")
    pi = next(s for s in j.segs if s["name"] == "__PRELINK_INFO")
    xml = xml[:lo] + new + xml[hi:]
    if len(xml) > pi["fs"]:
        raise ValueError("prelink plist 超出段大小")
    data[pi["fo"]:pi["fo"] + pi["fs"]] = xml.ljust(pi["fs"], b"\0")


def verify(out, builder):
    """读回产物：头链、各成员 plist、依赖、段位置、KASLR 槽、分支目标。"""
    k = Kernel(out)
    verify_header_chain(k, expected=[m.new_id for m in builder.members])
    slots = set(k.slide_slots())
    problems = []
    allowed = [(s["vm"], s["vm"] + s["vs"]) for s in k.segs if s["name"] in ("__TEXT_EXEC", "__PLK_TEXT_EXEC") and s["vs"]]
    needs = {b: [d for d in info.get("OSBundleLibraries", {}) if d in k.kexts] for b, info in k.kexts.items()}
    for m in builder.members:
        before, ahead = set(), list(needs[m.new_id])
        while ahead:
            if (b := ahead.pop()) not in before:
                before.add(b)
                ahead += needs[b]
        if m.new_id in before:
            problems.append(f"{m.new_id}: 依赖绕回了自己，内核不会加载它")
    for m in builder.members:
        info = k.kexts[m.new_id]
        for a in m.slide:
            if a not in slots:
                problems.append(f"{m.new_id}: 槽 {a:#x} 没登记")
            value = struct.unpack("<Q", k.read(a, 8))[0]
            if not 0xfffffff000000000 <= value < 0xfffffff010000000:
                problems.append(f"{m.new_id}: 槽 {a:#x} 的值 {value:#x} 不像地址")
        kmod = info["_PrelinkKmodInfo"]
        if kmod + 0x9c in slots:
            problems.append(f"{m.new_id}: kmod_info.address 被登记了")
        segs = {s["name"]: s for s in k.ksegments(m.new_id)}
        for name, piece in m.pieces.items():
            if segs[name]["vm"] != piece["va"]:
                problems.append(f"{m.new_id}: 段 {name} 地址不符")
        code = segs["__TEXT_EXEC"]
        raw = k.read(code["vm"], code["vs"])
        words = np.frombuffer(raw, dtype="<u4")
        own = [(x.va["__TEXT_EXEC"], x.va["__TEXT_EXEC"] + x.exec_size) for x in builder.members]
        for kind in (0x94000000, 0x14000000):
            for i in np.nonzero((words & 0xfc000000) == kind)[0]:
                imm = int(words[i]) & 0x3ffffff
                if imm & 0x2000000:
                    imm -= 0x4000000
                t = code["vm"] + int(i) * 4 + imm * 4
                if not any(lo <= t < hi for lo, hi in own + allowed):
                    problems.append(f"{m.new_id}: 分支 {code['vm'] + int(i) * 4:#x} → {t:#x} 不在成员代码也不在内核 __TEXT_EXEC 里")
    return problems
