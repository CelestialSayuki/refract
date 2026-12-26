"""把旧内核里的一个 kext 整段写进新内核（carry_build.py 用）。纯离线。

放置规则
  __TEXT  复用 strip_tv 留下的头桩槽（__PRELINK_TEXT 链上、不属于任何 plist kext 的头），取放得下的最小一个；新头的 __TEXT.filesize/vmsize
          取槽的 filesize，于是 align64 步长不变、链不断，_PrelinkExecutableSize 同步改成它。
  其余    按保护位归类（代码、只读数据、数据），放进对应大段里最合适的全零空隙。几段代码（合成出来的 kext）之间可能有短跳，排在一起。
重定位与写回用 patches/lib/epitaxy（relocate / emit）：
  kmod_info+0x9c 只写入重映射值、不进 KASLR 表，+0xb4/+0xbc 必须是旧内核的指针槽；
  指针槽按段搬到新地址并追加到 _PrelinkLinkKASLROffsets；plist 元信息压缩、OSBundleRequired=Root。
写完后 verify() 重新解析输出并独立复核，任何一项不过都抛 ValueError。
"""
import re
import struct
from bisect import bisect_left

import numpy as np

from patches.lib.kernel.image import Kernel
from patches.lib.kernel.kext_layout import Claims, _gaps, check_region, prelink_text_chain, verify_header_chain
from patches.lib.epitaxy import emit, isa
from patches.lib.epitaxy.classes.kc import KC, ldst_shift
from patches.lib.epitaxy.relocate import _decode, relocate_code

HOSTS_BY_KIND = {"code": ("__PLK_TEXT_EXEC",), "const": ("__PLK_DATA_CONST", "__PRELINK_DATA"), "data": ("__PRELINK_DATA",)}      # 按顺序尝试
KERNEL_SECTION_HOSTS = ("__PRELINK_TEXT", "__PLK_TEXT_EXEC", "__PRELINK_DATA", "__PLK_DATA_CONST", "__PRELINK_INFO")
SPLIT_MIN = 0x1000   # 桩槽余量不小于这个才切分
MASK = (1 << 64) - 1
NOP = 0xd503201f


# ------------------------------------------------------------------ 布局

def header_slots(k):
    """__PRELINK_TEXT 链上不属于任何 plist kext 的头（strip_tv 的桩）。返回 [(addr, text_filesize, step)] 升序。"""
    headers, _ = prelink_text_chain(k)
    used = {i["_PrelinkExecutableLoadAddr"] for i in k.kexts.values() if "_PrelinkExecutableLoadAddr" in i}
    out = []
    for h in headers:
        if h["address"] in used:
            continue
        sizeofcmds = struct.unpack("<I", k.read(h["address"] + 20, 4))[0]
        end = h["address"] + h["step"]
        body = (32 + sizeofcmds + 15) & ~15
        if any(k.read(h["address"] + body, end - h["address"] - body)):
            raise ValueError(f"链上头 {h['address']:#x} 不在 plist 里，但桩之后不是全零，不能当空槽")
        out.append((h["address"], h["text_filesize"], h["step"]))
    return out


def _claims(target):
    claims = Claims(target.k.claims(), target.slots())
    for seg in target.k.segs:
        if seg["name"] not in KERNEL_SECTION_HOSTS:
            claims += [(s["addr"], s["addr"] + s["size"], "kernel/" + s["name"])
                       for s in seg["sections"] if s["size"]]
    return claims


def _alloc(target, size, align, hosts, claims):
    """hosts 里最小的足够全零空隙（best-fit）；返回 (address, host)。不写任何东西。"""
    best = None
    for host_name in hosts:
        host = next((s for s in target.k.segs if s["name"] == host_name), None)
        if host is None:
            continue
        low, high = host["vm"], host["vm"] + host["fs"]
        raw = target.k.read(low, host["fs"])
        for start, end in _gaps(low, high, claims):
            for m in re.finditer(rb"\0{%d,}" % size, raw[start - low:end - low]):
                address = (start + m.start() + align - 1) & ~(align - 1)
                run = start + m.end() - address
                if address + size <= start + m.end() and (best is None or run < best[0]):
                    best = (run, address, host_name)
    if best is None:
        raise ValueError(f"{hosts}: 没有 {size:#x} 字节的全零空隙")
    _, address, host_name = best
    host = next(s for s in target.k.segs if s["name"] == host_name)
    check_region(address, size, host["vm"], target.k.read(host["vm"], host["fs"]), claims)
    claims.append((address, address + size, "new kext"))
    return address, host_name


def _kind(seg):
    if seg["name"] == "__TEXT":
        return "text"
    if seg["prot"] & 4:
        return "code"
    return "data" if seg["prot"] & 2 else "const"


def _alignment(seg):
    align = max([16] + [1 << struct.unpack_from("<I", x["raw"], 52)[0] for x in seg["sections"]])
    if seg["vm"] % align:
        raise ValueError(f"{seg['name']}: 旧地址不满足 {align} 对齐")
    return align


def plan_layout(donor, target, bundle):
    segs = [s for s in donor.k.ksegments(bundle) if s["vs"]]
    if any(s["name"] == "__LINKEDIT" for s in segs):
        raise ValueError(f"{bundle}: __LINKEDIT 非空")
    text = next(s for s in segs if s["name"] == "__TEXT")
    if text["vs"] != text["fs"]:
        raise ValueError(f"{bundle}: __TEXT 不是整段落盘")
    fits = [s for s in header_slots(target.k) if s[1] >= text["vs"]]
    if not fits:
        raise ValueError(f"{bundle}: 没有 filesize >= {text['vs']:#x} 的头桩槽")
    slot = min(fits, key=lambda s: (s[1], s[0]))
    used = (text["vs"] + 63) & ~63
    if slot[1] - used < SPLIT_MIN:
        used = slot[1]
    pieces = [dict(name="__TEXT", old=text["vm"], new=slot[0], size=text["vs"], slot_size=used, host="__PRELINK_TEXT", kind="text")]
    if used != slot[1]:
        # 大桩槽切开：kext 头只占 align64(__TEXT)，余下原地写一个同格式的桩头接上链（链按 align64(filesize) 走）
        pieces[0]["split"] = dict(address=slot[0] + used, size=slot[1] - used, stub=slot[0])
    claims = _claims(target)
    place = lambda s, address, host: pieces.append(dict(name=s["name"], old=s["vm"], new=address, size=s["vs"], host=host, kind=_kind(s)))
    if code := [s for s in segs if _kind(s) == "code"]:
        total = sum((s["vs"] + 15) & ~15 for s in code[:-1]) + code[-1]["vs"]
        if len(code) > 1 and total > 1 << 20:
            raise ValueError(f"{bundle}: 代码段合计 {total:#x} 超过短跳射程")
        cursor, host = _alloc(target, total, max(map(_alignment, code)), HOSTS_BY_KIND["code"], claims)
        for s in code:
            place(s, cursor, host)
            cursor += (s["vs"] + 15) & ~15
    for kind in ("const", "data"):
        for s in segs:
            if _kind(s) != kind:
                continue
            for one in HOSTS_BY_KIND[kind]:                  # 前一个放不下才用后一个
                try:
                    place(s, *_alloc(target, s["vs"], _alignment(s), (one,), claims))
                    break
                except ValueError:
                    if one == HOSTS_BY_KIND[kind][-1]:
                        raise
    return pieces


# ------------------------------------------------------------------ 依赖

def library_fits(have, need):
    """目标里的 kext（have）满不满足 OSBundleLibraries 写的版本。"""
    def vtuple(s):
        m = re.match(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", s)
        return tuple(int(x or 0) for x in m.groups())
    compat = have.get("OSBundleCompatibleVersion", have.get("CFBundleVersion", "0"))
    return vtuple(compat) <= vtuple(need) <= vtuple(have["CFBundleVersion"])


def check_libraries(target, info):
    """OSBundleLibraries 必须都在目标里且版本兼容（OSKext::resolveDependencies 会查）。"""
    problems = []
    for lib, need in info.get("OSBundleLibraries", {}).items():
        have = target.k.kexts.get(lib)
        if have is None:
            problems.append(f"{lib}: 目标里没有")
            continue
        compat = have.get("OSBundleCompatibleVersion", have.get("CFBundleVersion", "0"))
        if not library_fits(have, need):
            problems.append(f"{lib}: 要求 {need}，目标 compat={compat} version={have['CFBundleVersion']}")
    if problems:
        raise ValueError("依赖不满足: " + "; ".join(problems))


RUNTIME_KEYS = ("CFBundleIdentifier", "CFBundleName", "CFBundleVersion", "CFBundlePackageType", "CFBundleExecutable",
                "OSBundleCompatibleVersion", "OSBundleLibraries", "IOKitPersonalities", "OSBundleRequired", "_PrelinkExecutableLoadAddr",
                "_PrelinkExecutableSourceAddr", "_PrelinkExecutableSize", "_PrelinkKmodInfo", "_PrelinkBundlePath",
                "_PrelinkExecutableRelativePath")


# ------------------------------------------------------------------ 写入

def transplant_kext(target, donor, bundle, out_path, overrides, resolver, drop_libraries=()):
    """overrides：{旧地址: 新地址}，kext 引用的外部地址都要有；重定位时另外碰到的由 resolver 找。
    返回 (布局, 新内容, 复核函数)，不写文件。"""
    if bundle in target.k.kexts:
        raise ValueError(f"{bundle}: 目标里已存在")
    info = {k: v for k, v in donor.k.kexts[bundle].items() if k in RUNTIME_KEYS}
    info["OSBundleLibraries"] = {k: v for k, v in info.get("OSBundleLibraries", {}).items() if k not in drop_libraries}
    check_libraries(target, info)
    pieces = plan_layout(donor, target, bundle)
    table = dict(overrides)

    def outside(va):
        if va not in table:
            r = resolver.resolve(va)
            if r["method"] in ("none", "ambiguous") or "short signature" in (r.get("note") or ""):
                raise ValueError(f"重定位遇到没有对应的外部地址 {va:#x}: {r['method']} {r.get('note')}")
            table[va] = r["target"]
        return table[va]

    def remap(va):
        p = next((p for p in pieces if p["old"] <= va < p["old"] + p["size"]), None)
        return p["new"] + va - p["old"] if p else outside(va)

    buffers = {p["name"]: bytearray(donor.k.read(p["old"], p["size"])) for p in pieces}
    buffers["__TEXT"].extend(bytes(pieces[0]["slot_size"] - pieces[0]["size"]))
    code = [p for p in pieces if p["kind"] == "code"]
    tables = _jump_tables(donor.k, code, [p for p in pieces if p["kind"] != "code"], strict=len(code) > 1)

    def at(old):
        p = next(q for q in pieces if q["old"] <= old < q["old"] + q["size"])
        return p["name"], old - p["old"], p["kind"]
    for start, count, _, _, size, _, _ in tables:           # 代码段里的表是数据：重定位时当 nop 跳过
        name, off, kind = at(start)
        if kind == "code":
            lo, hi = off & ~3, (off + size * count + 3) & ~3
            buffers[name][lo:hi] = struct.pack("<I", NOP) * ((hi - lo) // 4)
    references = []
    for p in code:
        relocated, refs = relocate_code(bytes(buffers[p["name"]]), p["old"], remap)
        buffers[p["name"]] = bytearray(relocated)
        references += refs
    for start, count, targets, tbase, size, fmt, shift in tables:   # 表项 = (新目标 − 新基址) >> shift；不透明数据原样
        name, off, kind = at(start)
        if kind == "code":                                   # 被 nop 遮住的头尾字节先恢复
            lo, hi = off & ~3, (off + size * count + 3) & ~3
            buffers[name][lo:hi] = donor.k.read(start - off + lo, hi - lo)
        if targets is None:
            continue
        new = remap(tbase)
        values = [(remap(t) - new) >> shift for t in targets]
        if any(((remap(t) - new) & ((1 << shift) - 1)) for t in targets):
            raise ValueError(f"{start:#x}: 新跳转表项不能整除 {1 << shift}")
        try:
            buffers[name][off:off + size * count] = struct.pack("<%d%s" % (count, fmt), *values)
        except struct.error:
            raise ValueError(f"{start:#x}: 新跳转表项超出 {size} 字节")

    every = donor.slots()
    slots = sorted({a for p in pieces for a in every[bisect_left(every, p["old"]):bisect_left(every, p["old"] + p["size"])]})
    kmod = info["_PrelinkKmodInfo"]
    pointer_refs = emit.relocate_pointers(donor.k, buffers, pieces, slots, kmod, remap)
    emit.check_unaccounted(donor.k, [p for p in pieces if p["kind"] in ("data", "const")], set(slots) | {kmod + emit.KMOD_ADDRESS})
    emit.rewrite_header(donor.k, target.k, bundle, buffers["__TEXT"], pieces, remap)

    info["OSBundleRequired"] = "Root"
    info.setdefault("IOKitPersonalities", {})
    for key in ("_PrelinkExecutableLoadAddr", "_PrelinkExecutableSourceAddr", "_PrelinkKmodInfo"):
        info[key] = remap(info[key])
    info["_PrelinkExecutableSize"] = pieces[0]["slot_size"]

    data = bytearray(target.k.data)
    split = pieces[0].get("split")
    if split:
        stub = bytearray(target.k.read(split["stub"], 32 + struct.unpack("<I", target.k.read(split["stub"] + 20, 4))[0]))
        if stub[40:46] != b"__TEXT" or struct.unpack_from("<I", stub, 32)[0] != 0x19:
            raise ValueError(f"桩头 {split['stub']:#x} 第一条不是 __TEXT 段命令")
        struct.pack_into("<QQQQ", stub, 56, split["address"], split["size"], 0, split["size"])
        off = target.k.offset(split["address"], split["size"])
        if any(data[off:off + split["size"]]):
            raise ValueError(f"切分出的桩区 {split['address']:#x} 不是全零")
        data[off:off + len(stub)] = stub
    slot_offset = target.k.offset(pieces[0]["new"], pieces[0]["slot_size"])
    data[slot_offset:slot_offset + pieces[0]["slot_size"]] = bytes(pieces[0]["slot_size"])
    emit.store_pieces(target.k, data, buffers, pieces)
    added = [remap(a) for a in slots]
    emit.patch_plist(target.k, data, info, added, compact_added=True, append=True)
    data = bytes(data)
    return pieces, data, lambda: verify(Kernel(out_path, data), target, donor, bundle, pieces, table, references, pointer_refs, added, info, tables)


# ------------------------------------------------------------------ 复核

FMT = {("ldrsw", 4): "i", ("ldrsh", 2): "h", ("ldrh", 2): "H", ("ldrb", 1): "B", ("ldrsb", 1): "b"}


_TABLES = {}


def _jump_tables(k, code, data=(), strict=True):
    """_find_tables 的结果按输入记住：接力搬运时提前算好（jump_tables）。"""
    key = (strict, *((p["old"], p["size"], hash(k.read(p["old"], p["size"]))) for p in code), *sorted((p["old"], p["size"]) for p in data))
    if key not in _TABLES:
        _TABLES[key] = _find_tables(k, code, data, strict)
    return _TABLES[key]


def jump_tables(k, bundle):
    """搬运时要的反汇编和跳转表，提前算好。"""
    pieces = [dict(old=s["vm"], size=s["vs"], kind=_kind(s)) for s in k.ksegments(bundle) if s["vs"]]
    code = [p for p in pieces if p["kind"] == "code"]
    for p in code:
        _decode(k.read(p["old"], p["size"] & ~3), p["old"])
    _jump_tables(k, code, [p for p in pieces if p["kind"] != "code"], strict=len(code) > 1)


class _Listing:
    """一段代码的反汇编，用到哪条才解哪条。"""

    def __init__(self, md, raw, base):
        self.md, self.raw, self.base, self.known = md, bytes(raw), base, {}

    def __len__(self):
        return len(self.raw) // 4

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[n] for n in range(*i.indices(len(self)))]
        if i not in self.known:
            self.known[i] = next(self.md.disasm(self.raw[4 * i:4 * i + 4], self.base + 4 * i))
        return self.known[i]


def _find_tables(k, code, data=(), strict=True):
    """switch 跳转表：表项 = (目标 − 基址) >> shift。两种形状：
      A  adr xT, 表 ; ldrsw xA, [xT, xI, lsl #2] ; add xA, xA, xT ; br xA           （基址 = 表）
      B  adrp/add xT, 表 ; adr xL, 标签 ; ldr{sw,h,b} xA, [xT, xI{, lsl}] ; add xL, xL, xA{, lsl #s} ; br xL
    表项数由紧前的 cmp #N ; b.hi（N+1 项）或 b.hs（N 项）给出。表须在本 kext 的代码段或 data 段里。
    返回 [(表地址, 项数, [旧目标], 基址, 项宽, 格式, shift)]，另加不透明数据 (地址, 字数, None, ...)。"""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.skipdata = True
    md.detail = True
    inside = lambda a: any(p["old"] <= a < p["old"] + p["size"] for p in code)
    known = lambda a: inside(a) or any(p["old"] <= a < p["old"] + p["size"] for p in data)
    out = {}
    listings = [_Listing(md, k.read(p["old"], p["size"]), p["old"]) for p in code]
    into = {}                                            # 直接跳转目标 -> 跳转指令地址
    for ins in listings:
        w = _words(ins.raw)
        for size, low, hit in ((26, 0, w & 0xfc000000 == 0x14000000), (19, 5, (w & 0xff000010 == 0x54000000) | (w & 0x7e000000 == 0x34000000)),
                               (14, 5, w & 0x7e000000 == 0x36000000)):
            at = np.nonzero(hit)[0]
            far = (w[at] >> low & (1 << size) - 1).astype(np.int64)
            for i, t in zip(at.tolist(), (at + far - (far >> size - 1 << size)).tolist()):
                into.setdefault(ins.base + 4 * t & MASK, []).append(ins.base + 4 * i)

    def line(a):
        return next((x[(a - x.base) // 4] for x in listings if 0 <= a - x.base < 4 * len(x) and not (a - x.base) % 4), None)

    def find_origin(reg, at, budget=16, depth=0):
        """reg 在 at 之前最近一次由 adr / adrp+add 赋值的地址；块首（前一条是无条件 b）就顺着跳进来的分支继续找。"""
        a = at - 4
        while budget > 0 and (y := line(a)) is not None:
            if y.mnemonic in ("adr", "add", "adrp") and y.reg_name(y.operands[0].reg) == reg:
                if y.mnemonic == "adr":
                    return y.operands[1].imm & MASK
                if y.mnemonic == "add" and y.operands[2].type == 2 and (z := line(a - 4)) is not None \
                        and z.mnemonic == "adrp" and z.reg_name(z.operands[0].reg) == reg:
                    return (z.operands[1].imm + y.operands[2].imm) & MASK
                return None
            if y.mnemonic in ("b", "br", "ret") or (y.mnemonic in ("bl", "blr") and reg not in ("x19", "x20", "x21", "x22", "x23", "x24", "x25", "x26", "x27", "x28")):
                break
            if y.mnemonic != "nop" and y.operands and y.operands[0].type == 1 and y.reg_name(y.operands[0].reg) == reg:
                return None
            a -= 4
            budget -= 1
        if depth > 2:
            return None
        found = {find_origin(reg, src, 16, depth + 1) for src in into.get(a + 4, ())}
        return found.pop() if len(found) == 1 else None
    for ins in listings:
        for n in np.nonzero(_words(ins.raw) & 0xfffffc1f == 0xd61f0000)[0].tolist():
            x = ins[n]
            rb = x.reg_name(x.operands[0].reg)
            win = [y for y in ins[max(0, n - 8):n] if y.mnemonic != "nop"]
            writes = lambda y, r: y.operands and y.operands[0].type == 1 and \
                y.reg_name(y.operands[0].reg).replace("w", "x", 1) == r
            ai = next((i for i in range(len(win) - 1, max(-1, len(win) - 4), -1) if writes(win[i], rb)), None)
            if ai is None or ai == 0:
                continue
            add = win[ai]
            li = next((i for i in range(ai - 1, max(-1, ai - 4), -1)
                       if win[i].mnemonic in ("ldrsw", "ldrsh", "ldrh", "ldrb", "ldrsb")), None)
            if add.mnemonic != "add" or li is None or len(add.operands) != 3 or add.operands[2].type != 1:
                continue
            load = win[li]
            if len(load.operands) != 2 or not load.operands[1].mem.index:
                continue
            ra = load.reg_name(load.operands[0].reg).replace("w", "x", 1)
            rt = load.reg_name(load.operands[1].mem.base)
            srcs = [add.reg_name(add.operands[i].reg).replace("w", "x", 1) for i in (1, 2)]
            if ra not in srcs:
                continue
            rl = srcs[0] if srcs[1] == ra else srcs[1]
            shift = add.operands[2].shift.value if add.operands[2].shift.type else 0
            # 基址寄存器 rl 与表寄存器 rt 的来源（往前找 adr / adrp+add）
            def origin(reg):
                for m in range(n - 1, max(-1, n - 12), -1):
                    y = ins[m]
                    if y.mnemonic == "adr" and y.reg_name(y.operands[0].reg) == reg:
                        return y.operands[1].imm & MASK
                    if y.mnemonic == "add" and y.reg_name(y.operands[0].reg) == reg and y.operands[2].type == 2 \
                            and m and ins[m - 1].mnemonic == "adrp" and ins[m - 1].reg_name(ins[m - 1].operands[0].reg) == reg:
                        return (ins[m - 1].operands[1].imm + y.operands[2].imm) & MASK
                return None
            base, table = find_origin(rl, add.address), find_origin(rt, load.address)
            if base is None or table is None:
                # 单段代码（基址标签与目标同段搬动）不改表也对，非严格模式跳过；多段旧内核必须认出来
                if not strict:
                    continue
                raise ValueError(f"{x.address:#x}: 跳转表基址/表地址找不到")
            size = {"ldrsw": 4, "ldrsh": 2, "ldrh": 2, "ldrb": 1, "ldrsb": 1}[load.mnemonic]
            fmt = FMT[(load.mnemonic, size)]
            count = None
            for m in range(max(0, n - 14), n):                  # cmp #N，其后 3 条内的 b.hi（N+1 项）/ b.hs（N 项）
                y = ins[m]
                if y.mnemonic == "cmp" and len(y.operands) == 2 and y.operands[1].type == 2:
                    z = next((z for z in ins[m + 1:m + 4] if z.mnemonic.startswith("b.")), None)
                    if z is not None and z.mnemonic in ("b.hi", "b.hs"):
                        count = y.operands[1].imm + (1 if z.mnemonic == "b.hi" else 0)
            if count is None:                                   # and wI, wX, #(2^k − 1) 限定的下标
                ri = load.reg_name(load.operands[1].mem.index).replace("x", "w", 1)
                for m in range(n - 1, max(-1, n - 14), -1):
                    y = ins[m]
                    if y.mnemonic == "and" and y.reg_name(y.operands[0].reg).replace("x", "w", 1) == ri \
                            and len(y.operands) == 3 and y.operands[2].type == 2 and not (y.operands[2].imm + 1) & y.operands[2].imm:
                        count = y.operands[2].imm + 1
                        break
            if count is None or not known(table) or not inside(base):
                if not strict:
                    continue
                raise ValueError(f"{x.address:#x}: 跳转表项数/位置不认识")
            entries = struct.unpack("<%d%s" % (count, fmt), k.read(table, size * count))
            targets = [(base + (e << shift)) & MASK for e in entries]
            if not all(inside(t) for t in targets):
                raise ValueError(f"{table:#x}: 跳转表目标不在本 kext 代码里")
            row = (count, targets, base, size, fmt, shift)
            if table in out and out[table] != row:
                raise ValueError(f"{table:#x}: 同一张表两种解读")
            out[table] = row
    found = [(t,) + r for t, r in sorted(out.items())]
    # 剩下解不成指令的字（没有任何指令引用的残留表等）：按不透明数据原样搬（targets=None），重定位时跳过
    for p in code:
        raw = bytearray(k.read(p["old"], p["size"]))
        for t, c, _, _, size, _, _ in found:
            if p["old"] <= t < p["old"] + p["size"]:
                a = t - p["old"]
                b = (a + size * c + 3) & ~3
                raw[a & ~3:b] = struct.pack("<I", NOP) * ((b - (a & ~3)) // 4)
        whole = len(raw) & ~3
        bad = [4 * i for i, x in enumerate(_decode(bytes(raw[:whole]), p["old"])[1]) if x.kind == "data"] + ([whole] if len(raw) > whole else [])
        runs = []
        for i in bad:
            if runs and i - runs[-1][1] <= 12:                # 间隔不超过 2 个字的合并（数据里偶尔能解成指令）
                runs[-1][1] = i + 4
            else:
                runs.append([i, i + 4])
        found += [(p["old"] + a, (b - a) // 4, None, None, 4, None, 0) for a, b in runs]
    return sorted(found, key=lambda x: x[0])


def _words(raw):
    return np.frombuffer(raw[:len(raw) & ~3], dtype="<u4")


def _pc_targets(words, base):
    """b/bl/b.cond/cbz/tbz/adr 的目标与 adrp+add/ldr/str 配对（窗口 5 条）的目标，按指令序号索引。"""
    out = {}
    for i, w in enumerate(map(int, words)):
        pc = base + 4 * i
        target = isa.branch_target(w, pc)
        if target is not None:
            out[i] = target & MASK
        elif (w & 0x1f000000) == 0x10000000:
            if not w >> 31:
                out[i] = isa.adr_target(w, pc) & MASK
            else:
                page = isa.adr_target(w, pc) & MASK
                rd = w & 31
                for j in range(i + 1, min(i + 6, len(words))):
                    y = int(words[j])
                    if (y >> 5) & 31 == rd and (y & 0x7f800000) == 0x11000000:
                        out[i] = (page + (((y >> 10) & 0xfff) << (12 if (y >> 22) & 1 else 0))) & MASK
                        break
                    if (y >> 5) & 31 == rd and (y & 0x3b000000) == 0x39000000:
                        out[i] = (page + (((y >> 10) & 0xfff) << ldst_shift(y))) & MASK
                        break
                    if y & 31 == rd and (y & 0x1f000000) != 0x08000000:
                        break
    return out


def _verify_code(out, donor, pieces, code, table, references, tables=()):
    """一段代码逐条复核 pc 相对目标与改动范围。"""
    base_old = code["old"]
    dw, ow = _words(donor.k.read(base_old, code["size"])), _words(out.read(code["new"], code["size"]))

    def where(old):
        for p in pieces:
            if p["old"] <= old < p["old"] + p["size"]:
                return p["new"] + old - p["old"]
        raise ValueError(f"{old:#x} 不在新段内")
    skip = set()
    for t, count, targets, tbase, size, fmt, shift in tables:   # 跳转表：逐项核后从逐字比较里剔除
        if targets is not None:
            base_new = where(tbase)
            got = struct.unpack("<%d%s" % (count, fmt), out.read(where(t), size * count))
            if list(got) != [(where(x) - base_new) >> shift for x in targets]:
                raise ValueError(f"跳转表 {t:#x} 表项不对")
        if not base_old <= t < base_old + code["size"]:
            continue
        if targets is None and out.read(where(t), 4 * count) != donor.k.read(t, 4 * count):
            raise ValueError(f"不透明数据 {t:#x} 没有原样搬")
        first = (t - base_old) // 4
        skip |= set(range(first, (t + size * count + 3 - base_old) // 4))
    if skip:
        dw, ow = dw.copy(), ow.copy()
        idx = np.array(sorted(skip))
        dw[idx] = NOP
        ow[idx] = NOP
    dt, ot = _pc_targets(dw, base_old), _pc_targets(ow, code["new"])

    def expect(va):
        for p in pieces:
            if p["old"] <= va < p["old"] + p["size"]:
                return p["new"] + va - p["old"]
        return table[va]
    if set(dt) != set(ot):
        raise ValueError("重定位后 pc 相对指令集合变了")
    for i, target_va in dt.items():
        if ot[i] != expect(target_va):
            raise ValueError(f"指令 {expect(base_old + 4 * i):#x}: 目标 {ot[i]:#x} != 映射 {expect(target_va):#x}")
    changed = set(np.nonzero(dw != ow)[0].tolist())
    consumers = set()                                        # adrp 之后的 add/ldr/str 页内偏移也会变
    for i in dt:
        if (int(dw[i]) & 0x9f000000) == 0x90000000:
            rd = int(dw[i]) & 31
            for j in range(i + 1, min(i + 65, len(dw))):     # relocate_code 沿 CFG 跟随别名，窗口放宽；只是“允许被改”的上界
                y = int(dw[j])
                if (y >> 5) & 31 == rd and ((y & 0x7f800000) == 0x11000000 or (y & 0x3b000000) == 0x39000000):
                    consumers.add(j)
    # relocate_code 沿 CFG 找到的消费者（可能在分支之后、超出上面的窗口）
    consumers |= {(r["pc"] - base_old) // 4 for r in references if r["kind"].startswith("adrp/")}
    extra = sorted(changed - set(dt) - consumers)
    # adrp 的消费者在一条跳转之后，_pc_targets 的 5 条窗口里看不到配对（relocate_code 沿 CFG 跟过去改了）：
    # 旧页 -> 新页必须与某条记录的消费者引用一致
    pages = {((r["old"] & ~0xfff) & MASK, (r["new"] & ~0xfff) & MASK) for r in references if r["kind"].startswith("adrp/")}
    extra = [i for i in extra if not ((int(dw[i]) & 0x9f000000) == 0x90000000 and (int(ow[i]) & 0x9f00001f) == (int(dw[i]) & 0x9f00001f)
             and (isa.adr_target(int(dw[i]), base_old + 4 * i), isa.adr_target(int(ow[i]), code["new"] + 4 * i)) in pages)]
    if extra:
        i = extra[0]
        raise ValueError(f"有非 pc 相对/adrp 消费者的指令字被改动：{len(extra)} 处，首个旧地址 {base_old + 4 * i:#x} "
                         f"{int(dw[i]):#010x} -> {int(ow[i]):#010x}")


def verify(out, target, donor, bundle, pieces, table, references, pointer_refs, added, info, tables=()):
    old = target.k
    if len(out.data) != len(old.data):
        raise ValueError("输出长度变了")
    if [(s["name"], s["vm"], s["vs"], s["fo"], s["fs"]) for s in out.segs] != \
            [(s["name"], s["vm"], s["vs"], s["fo"], s["fs"]) for s in old.segs]:
        raise ValueError("内核段表变了")
    pinfo = next(s for s in out.segs if s["name"] == "__PRELINK_INFO")
    if len(out.xml) > pinfo["fs"]:
        raise ValueError("plist 超出 __PRELINK_INFO")
    # 1. plist：原有 kext 全不变，新 kext 解析后与预期一致且含 personality
    if set(out.kexts) != set(old.kexts) | {bundle}:
        raise ValueError("kext 集合不对")
    for name, value in old.kexts.items():
        if out.kexts[name] != value:
            raise ValueError(f"{name}: 原有 plist 条目被改动")
    new = out.kexts[bundle]
    if {k: v for k, v in new.items()} != {k: v for k, v in info.items()}:
        raise ValueError("新 kext 的 plist 条目与预期不一致")
    # 2. KASLR 表
    slots = out.slide_slots()
    if slots != old.slide_slots() + added:
        raise ValueError("KASLR 表不是 旧表 + 新槽")
    base = next(s["vm"] for s in out.segs if s["name"] == "__PRELINK_TEXT")
    if any(not 0 <= a - base < 1 << 32 or a & 3 for a in added) or len(set(slots)) != len(slots):
        raise ValueError("新 KASLR 槽越界、未 4 字节对齐或重复（kmod_info 的 packed 槽只 4 对齐）")
    kmod = new["_PrelinkKmodInfo"]
    if kmod + 0x9c in set(slots) or not {kmod + 0xb4, kmod + 0xbc} <= set(added):
        raise ValueError("kmod_info 槽规则不满足")
    ranges = [(p["new"], p["new"] + p.get("slot_size", p["size"]), p["name"]) for p in pieces]
    for a in added:
        if not any(lo <= a and a + 8 <= hi for lo, hi, _ in ranges):
            raise ValueError(f"新槽 {a:#x} 不在新段内")
    valid = [(s["vm"], s["vm"] + s["vs"]) for s in out.segs if s["vs"] and not s["name"].startswith("__PLK_LINKEDIT")]

    def mapped(va):
        return any(lo <= va < hi for lo, hi in valid)
    for r in pointer_refs:
        value = struct.unpack("<Q", out.read(r["new_slot"], 8))[0]
        if value != r["new"] or not mapped(value):
            raise ValueError(f"槽 {r['new_slot']:#x} 内容 {value:#x} 不对或不在映射内")
    # 3. 头链
    chain = verify_header_chain(out, expected=(bundle,))
    if len(chain) != len(prelink_text_chain(old)[0]) + bool(pieces[0].get("split")):
        raise ValueError("头链长度变了")
    header = out.segments(out.offset(new["_PrelinkExecutableLoadAddr"]))
    listed = sorted((s["vm"], s["vs"]) for s in out.ksegments(bundle) if s["vs"])
    if listed != sorted((p["new"], p.get("slot_size", p["size"])) for p in pieces):
        raise ValueError("段命令与布局不一致")
    segs = {s["name"]: s for s in header}
    for p in pieces:
        s = segs[p["name"]]
        size = p.get("slot_size", p["size"])
        if (s["vm"], s["vs"], s["fs"], s["fo"]) != (p["new"], size, size, out.offset(p["new"])):
            raise ValueError(f"{p['name']} 段命令与布局不一致")
        for sec in s["sections"]:
            if not p["new"] <= sec["addr"] < p["new"] + size:
                raise ValueError(f"{p['name']},{sec['name']} 超出段")
    if any(s["name"] == "__LINKEDIT" for s in donor.k.ksegments(bundle)) and header[-1]["name"] != "__LINKEDIT":
        raise ValueError("段顺序异常")
    # 4. 字节差异只在新区域与 __PRELINK_INFO
    a, b = np.frombuffer(old.data, dtype=np.uint8), np.frombuffer(out.data, dtype=np.uint8)
    diff = np.nonzero(a != b)[0]
    split = pieces[0].get("split")
    stub = [(out.offset(split["address"]), out.offset(split["address"]) + 0x100)] if split else []
    allowed = sorted([(pinfo["fo"], pinfo["fo"] + pinfo["fs"])] + stub +
                     [(out.offset(lo), out.offset(lo) + hi - lo) for lo, hi, _ in ranges])
    starts = np.array([x[0] for x in allowed])
    ends = np.array([x[1] for x in allowed])
    pos = np.searchsorted(starts, diff, side="right") - 1
    bad = diff[(pos < 0) | (diff >= ends[np.maximum(pos, 0)])]
    if len(bad):
        raise ValueError(f"{len(bad)} 字节在允许范围外被改动，首个 {int(bad[0]):#x}")
    # 5. 代码独立复核：逐条 pc 相对指令/adrp 配对，输出目标 == remap(旧目标)；其余指令字逐字不变
    for p in pieces:
        if p["kind"] == "code":
            _verify_code(out, donor, pieces, p, table, references, tables)
    # 6. 外部目标必须落在某个 kext 或内核的段里，或者扩出来的空间里（前面搬进来的类变长后重放的虚表、补写的小函数）
    grown = [(s["vm"], s["vm"] + s["vs"]) for s in out.segs if s["name"].startswith(("__PRELINK_DATA", "__PLK_DATA_CONST", "__PLK_TEXT_EXEC"))]
    placed = KC(out)
    for va, to in table.items():
        if placed.owner(to) is None and not any(lo <= to < hi for lo, hi in grown):
            raise ValueError(f"外部 {va:#x} -> {to:#x} 不在任何段里")
