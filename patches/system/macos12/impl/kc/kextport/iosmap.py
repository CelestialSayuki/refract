"""macOS kext 符号名 → iOS KC 里同名 kext（无符号）的地址。

来源：类注册（gMetaClass、MetaClass vtable）、vtable 逐槽对应（虚函数）、构造链（C2(meta) 构造函数）、
D1/D2 同址、metaClass/superClass 常量指针，最后用调用图对齐补非虚函数：已知对应的两函数 bl 序列等长且
内核目标同名时，序列里 kext 内目标逐个配对，迭代到不动点。只收录无冲突的结果。
"""
import bisect
import difflib
import struct
from collections import defaultdict

from patches.system.macos12.impl.kc.kextport import abi


def _mangle(cls):
    return f"{len(cls)}{cls}"


class IOSMap:
    def __init__(self, fs, kernel, bundle, ksyms):
        self.fs, self.k, self.b = fs, kernel, bundle
        self.ksyms = ksyms                                  # iOS 内核 nm（名字 → 地址）
        self.kname = {v: n for n, v in ksyms.items()}
        self.names = defaultdict(list)
        for n, (v, b) in fs.syms.items():
            if b == bundle:
                self.names[v].append(n)
        self.p, self.classes = abi.ios_classes(kernel, bundle, ksyms["__ZN11OSMetaClassC2EPKcPKS_j"],
                                               abi.meta_alloc_index(fs))
        self.map, self.bad = {}, set()
        self.foreign = {}                                   # 别的 kext 的符号 → iOS 地址（调用对齐顺带得到）
        self._classes()
        self._policy()
        self._propagate()

    def put(self, name, va):
        if name in self.bad:
            return
        old = self.map.setdefault(name, va)
        if old != va:
            self.bad.add(name)
            del self.map[name]

    def _classes(self):
        fs, k = self.fs, self.k
        const = [(s["vm"], s["vm"] + s["vs"]) for s in self.p.segs if s["name"] == "__DATA_CONST"]
        ptrs = defaultdict(list)
        for lo, hi in const:
            raw = k.read(lo, hi - lo)
            for i in range(0, len(raw) - 7, 8):
                ptrs[struct.unpack_from("<Q", raw, i)[0]].append(lo + i)
        by_meta = {c["meta"]: n for n, c in self.classes.items()}
        for n, c in self.classes.items():
            m = _mangle(n)
            self.put(f"__ZN{m}10gMetaClassE", c["meta"])
            self.put(f"__ZTVN{m}9MetaClassE", c["meta_vt"])
            if ptrs.get(c["meta"]):
                self.put(f"__ZN{m}9metaClassE", ptrs[c["meta"]][0])
            sup = c["super_meta"]
            if sup and ptrs.get(sup):
                self.put(f"__ZN{m}10superClassE", ptrs[sup][0])
            if c.get("ctor"):
                self.put(f"__ZN{m}C2EPK11OSMetaClass", c["ctor"])
            zt = f"__ZTV{m}"
            if not c["vt"] or zt not in fs.syms:
                continue
            mv = abi.unpad(fs, abi.mac_vtable(fs, fs.syms[zt][0] + 16))
            iv = abi.ios_vtable(k, c["vt"])
            if len(mv) != len(iv):
                continue
            self.put(zt, c["vt"] - 16)
            for (_, f), v in zip(mv, iv):
                for name in self.names.get(f.target, ()):
                    self.put(name, v)
        for v, names in self.names.items():                # D2 与 D1 同址：D1 已知则 D2 同
            d1 = [n for n in names if n.endswith("D1Ev")]
            for n in d1:
                if n in self.map:
                    for o in names:
                        if o.endswith("D2Ev"):
                            self.put(o, self.map[n])

    # ---- 调用图对齐
    def _mac_funcs(self):
        sec = self.fs.section(self.b, "__TEXT_EXEC", "__text")
        lo, hi = sec["addr"], sec["addr"] + sec["size"]
        starts = sorted(v for v in self.names if lo <= v < hi)
        return starts, hi

    def _policy(self):
        """MAC 策略：两边 mac_policy_register(conf) 的 conf->mpc_ops（+0x20）是同一布局的 mac_policy_ops
        （xnu-8020 两边同源），逐槽配对 hook 函数，给调用图对齐当锚点。"""
        fs, k = self.fs, self.k
        reg = fs.syms.get("_mac_policy_register")
        ireg = self.ksyms.get("_mac_policy_register")
        if not reg or not ireg:
            return
        mconf = None
        stubs = {a for a, t in fs.stubs(self.b).items() if t == reg[0]}
        for seg in fs.kseg[self.b]:
            if seg["name"] != "__TEXT_EXEC":
                continue
            raw = fs.read(seg["vm"], seg["vs"])
            for i in range(0, len(raw) - 3, 4):
                w = struct.unpack_from("<I", raw, i)[0]
                pc = seg["vm"] + i
                if w & 0xfc000000 != 0x94000000 or pc + ((((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) << 2) not in stubs:
                    continue
                for j in range(i - 4, max(-4, i - 64), -4):         # add x0, xN, #lo ← adrp xN
                    a = struct.unpack_from("<I", raw, j)[0]
                    if a & 0xffc0001f == 0x91000000:
                        rn, lo = (a >> 5) & 31, (a >> 10) & 0xfff
                        for q in range(j - 4, max(-4, j - 64), -4):
                            b = struct.unpack_from("<I", raw, q)[0]
                            if b & 0x9f00001f == 0x90000000 | rn:
                                from patches.system.macos12.impl.kc.kextport.fileset import adrp_target
                                mconf = adrp_target(seg["vm"] + q, b) + lo
                                break
                        break
        iconf = []
        lo, size = self.p.text

        def on_bl(pc, t, regs):
            if self.p.resolve(t) == ireg and 0 in regs:
                iconf.append(regs[0])
        self.p.track(lo, lo + size, on_bl=on_bl)
        if mconf is None or len(set(iconf)) != 1:
            return
        mops = fs.fixups[mconf + 0x20].target
        iops = struct.unpack("<Q", k.read(iconf[0] + 0x20, 8))[0]
        for i in range(0, 0x1000, 8):
            f = fs.fixups.get(mops + i)
            try:
                v = struct.unpack("<Q", k.read(iops + i, 8))[0]
            except Exception:
                break
            if f and fs.owner(f.target)[0] == self.b and lo <= v < lo + size:
                for n in self.names[f.target]:
                    self.put(n, v)

    def _mac_calls(self, f, end, stubs):
        raw = self.fs.read(f, end - f)
        out = []
        for i in range(0, len(raw), 4):
            w = struct.unpack_from("<I", raw, i)[0]
            if w & 0xfc000000 == 0x94000000:
                t = f + i + ((((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) << 2)
                out.append(stubs.get(t, t))
        return out

    def _propagate(self):
        fs = self.fs
        starts, hi = self._mac_funcs()
        stubs = fs.stubs(self.b)
        mac_end = {f: (starts[j + 1] if j + 1 < len(starts) else hi) for j, f in enumerate(starts)}
        ifuncs = sorted(set(self.p.functions()) | {v for v in self.map.values()
                                                   if self.p.text[0] <= v < self.p.text[0] + self.p.text[1]})
        ihi = self.p.text[0] + self.p.text[1]

        def iend(f):
            j = bisect.bisect_right(ifuncs, f)
            return ifuncs[j] if j < len(ifuncs) else ihi
        mine = lambda va: fs.owner(va)[0] == self.b
        pairs = {}                                      # mac 函数 → iOS 函数
        fcand = defaultdict(set)
        for f in starts:
            for n in self.names[f]:
                v = self.map.get(n)
                if v and self.p.text[0] <= v < ihi:
                    pairs[f] = v
        todo = list(pairs)
        while todo:
            f = todo.pop()
            if pairs[f] is None:                        # 已判冲突
                continue
            mc = self._mac_calls(f, mac_end[f], stubs)
            ic = self.p.calls(pairs[f], iend(pairs[f]))
            ta = [fs.sym_at(a) or "?" if not mine(a) else "INT" for a in mc]
            tb = [self.kname.get(b, "?") if not (self.p.text[0] <= b < ihi) else "INT" for b in ic]
            sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
            if sm.ratio() < 0.8:
                continue
            for op, a0, a1, b0, b1 in sm.get_opcodes():        # 等长替换段：外部 kext 符号 ↔ iOS 外部地址
                if op == "replace" and a1 - a0 == b1 - b0:
                    for j in range(a1 - a0):
                        n, b = ta[a0 + j], ic[b0 + j]
                        if n not in ("?", "INT") and n not in self.ksyms and tb[b0 + j] == "?":
                            fcand[n].add(b)
            for blk in sm.get_matching_blocks():
                for j in range(blk.size):
                    a, b = mc[blk.a + j], ic[blk.b + j]
                    if ta[blk.a + j] != "INT" or a not in mac_end:
                        continue
                    if a in pairs:
                        if pairs[a] != b:
                            pairs[a] = None
                        continue
                    pairs[a] = b
                    todo.append(a)
        for f, v in pairs.items():
            if v:
                for n in self.names[f]:
                    self.put(n, v)
        self.foreign = {n: next(iter(v)) for n, v in fcand.items() if len(v) == 1}

    def resolve(self, name):
        return self.map.get(name)
