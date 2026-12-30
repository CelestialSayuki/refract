"""rewrite 用的 A64 小解码器与立即数改写（只覆盖数据流需要的指令，其余按"可能写 Rd"保守处理）。

decode(word, pc) → tuple，第 0 项是种类：
  ("adrp", rd, page) ("adr", rd, addr)
  ("addi", rd, rn, imm, sub, setflags, sf)            add/sub 立即数（imm 已含 lsl #12）；rd/rn=31 在非 S 形式下是 sp
  ("movr", rd, rm, sf)                                 orr xd, xzr, xm
  ("movz", rd, value, sf) ("movn", rd, value, sf) ("movk", rd, imm16, hw, sf)
  ("addr", rd, rn, rm, sub, setflags)                  add/sub 移位寄存器 / 扩展寄存器
  ("mem", load, rt, rt2, rn, off, size, form, simd, signed, wback)
        form：uimm（12 位无符号缩放）/ imm9（ldur/stur，9 位有符号不缩放）/ pre / post（9 位有符号，回写）/
              pair / pairpre / pairpost（7 位有符号按 size 缩放）/ reg（寄存器偏移）/ lit / excl / multi（SIMD 结构）
        size：访问宽度（字节；pair 是单个元素宽度）；off：字节偏移（post 形式是回写量，访问地址是 rn 本身）
  ("bl", target) ("b", target) ("bcond", target) ("cbz", rt, target) ("tbz", rt, target)
  ("blr", rn) ("br", rn) ("ret", rn) ("stop",)          stop = brk/udf/hlt
  ("other", writes)                                    writes：可能被写的通用寄存器集合（保守多报）

reencode(word, decoded, new_off) → 新指令字或 None（立即数放不下/对不齐）。
"""


def _sx(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def decode(x, pc):
    rd, rn = x & 31, (x >> 5) & 31
    # ---- 分支与系统
    if (x & 0x7c000000) == 0x14000000:
        target = pc + _sx(x & 0x3ffffff, 26) * 4
        return ("bl", target) if x >> 31 else ("b", target)
    if (x & 0xff000010) == 0x54000000:
        return ("bcond", pc + _sx((x >> 5) & 0x7ffff, 19) * 4)
    if (x & 0x7e000000) == 0x34000000:
        return ("cbz", rd, pc + _sx((x >> 5) & 0x7ffff, 19) * 4)
    if (x & 0x7e000000) == 0x36000000:
        return ("tbz", rd, pc + _sx((x >> 5) & 0x3fff, 14) * 4)
    if (x & 0xfffffc1f) == 0xd63f0000:
        return ("blr", rn)
    if (x & 0xfffffc1f) == 0xd61f0000:
        return ("br", rn)
    if (x & 0xfffffc1f) == 0xd65f0000:
        return ("ret", rn)
    if (x & 0xff000000) == 0xd4000000:
        return ("stop",) if (x & 0xffe0001f) in (0xd4200000, 0xd4400000) else ("other", frozenset())
    if x == 0 or (x & 0xffff0000) == 0:
        return ("stop",)
    if (x & 0xffc00000) == 0xd5000000:                       # 系统指令：L=1（mrs/sysl）写 Rt
        return ("other", frozenset((rd,)) if (x >> 21) & 1 and rd != 31 else frozenset())
    # ---- 数据处理（立即数）
    if (x & 0x1f000000) == 0x10000000:
        imm = _sx(((x >> 29) & 3) | (((x >> 5) & 0x7ffff) << 2), 21)
        if x >> 31:
            return ("adrp", rd, (pc & ~0xfff) + (imm << 12))
        return ("adr", rd, pc + imm)
    if (x & 0x1f000000) == 0x11000000:
        imm = ((x >> 10) & 0xfff) << (12 if (x >> 22) & 1 else 0)
        return ("addi", rd, rn, imm, (x >> 30) & 1, (x >> 29) & 1, x >> 31)
    if (x & 0x1f800000) == 0x12800000:
        opc, hw, imm = (x >> 29) & 3, (x >> 21) & 3, (x >> 5) & 0xffff
        sf = x >> 31
        if opc == 2:
            return ("movz", rd, imm << (16 * hw), sf)
        if opc == 0:
            v = ~(imm << (16 * hw)) & (0xffffffffffffffff if sf else 0xffffffff)
            return ("movn", rd, v, sf)
        if opc == 3:
            return ("movk", rd, imm, hw, sf)
    if (x & 0x1c000000) == 0x10000000:                       # 逻辑立即数/位域/抽取：写 Rd。31 只有非 S 的逻辑立即数是 sp，tst 等是零寄存器
        sp = (x & 0x1f800000) == 0x12000000 and (x >> 29) & 3 != 3
        return ("other", frozenset((rd,)) if rd != 31 or sp else frozenset())
    if (x & 0x1fe00000) == 0x1a400000:                       # ccmp/ccmn：低 4 位是条件标志，不写寄存器
        return ("other", frozenset())
    # ---- 数据处理（寄存器）
    if (x & 0x7fe0ffe0) == 0x2a0003e0:                       # orr rd, zr, rm（mov）
        return ("movr", rd, (x >> 16) & 31, x >> 31)
    if (x & 0x1f000000) == 0x0b000000:                       # add/sub 移位或扩展寄存器
        ext = (x >> 21) & 1
        return ("addr", rd, rn, (x >> 16) & 31, (x >> 30) & 1, (x >> 29) & 1, ext, x >> 31)
    if (x & 0x0e000000) == 0x0a000000:
        return ("other", frozenset((rd,)) if rd != 31 else frozenset())
    # ---- 读写内存
    if (x & 0x0a000000) == 0x08000000:
        return _decode_mem(x)
    # ---- SIMD/FP 数据处理：只有 fcvt→整数、fmov→通用寄存器、umov/smov 写通用寄存器，其余的 Rd 是向量寄存器。
    # 一律当成写 xRd 会让 `movi v0.16b,#0` 冲掉 x0 的类型，之后 [x0,#偏移] 全部静默漏改。
    if (x & 0x0e000000) == 0x0e000000:
        op = (x >> 16) & 7
        gpr = ((x & 0x5f20fc00) == 0x1e200000 and op not in (2, 3, 7) or                       # 浮点↔整数转换：scvtf/ucvtf/fmov(→FP) 除外
               (x & 0x5f200000) == 0x1e000000 and op in (0, 1) or                              # 定点转换 fcvtzs/fcvtzu
               (x & 0xbfe08400) == 0x0e000400 and (x >> 11) & 0xf in (5, 7))                   # smov/umov
        return ("other", frozenset((rd,)) if gpr and rd != 31 else frozenset())
    return ("other", frozenset((rd,)) if rd != 31 else frozenset())


def _decode_mem(x):
    rt, rn = x & 31, (x >> 5) & 31
    simd = (x >> 26) & 1
    if (x & 0x3b000000) == 0x39000000:                       # 无符号立即数
        size, opc = x >> 30, (x >> 22) & 3
        if simd:
            scale = size | ((opc >> 1) << 2)
            load = opc & 1
            signed = False
        else:
            scale = size
            if size == 3 and opc == 2:
                return ("other", frozenset())                  # prfm
            load, signed = opc != 0, opc >= 2
        return ("mem", bool(load), None if simd else rt, None, rn, ((x >> 10) & 0xfff) << scale,
                1 << scale, "uimm", bool(simd), signed, False)
    if (x & 0x3b200000) == 0x38000000:                       # 9 位有符号：ldur/stur、前/后变址、ldtr
        size, opc, kind = x >> 30, (x >> 22) & 3, (x >> 10) & 3
        imm = _sx((x >> 12) & 0x1ff, 9)
        if simd:
            scale, load, signed = size | ((opc >> 1) << 2), opc & 1, False
        else:
            scale = size
            if size == 3 and opc == 2:                       # prfum
                return ("other", frozenset())
            load, signed = opc != 0, opc >= 2
        form = {0: "imm9", 1: "post", 2: "imm9", 3: "pre"}[kind]
        return ("mem", bool(load), None if simd else rt, None, rn, imm, 1 << scale, form, bool(simd), signed, kind in (1, 3))
    if (x & 0x3b200c00) == 0x38200800:                       # 寄存器偏移
        size, opc = x >> 30, (x >> 22) & 3
        if simd:
            scale, load = size | ((opc >> 1) << 2), opc & 1
        else:
            scale, load = size, opc != 0 and not (size == 3 and opc == 2)
        return ("mem", bool(load), None if simd else rt, None, rn, (x >> 16) & 31, 1 << scale, "reg", bool(simd), False, False)
    if (x & 0x3b200c00) == 0x38200000:                       # v8.1 原子（A7 没有），保守：写 Rt
        return ("other", frozenset((rt,)) if rt != 31 else frozenset())
    if (x & 0x3a000000) == 0x28000000:                       # 成对
        opc, mode, load = x >> 30, (x >> 23) & 3, (x >> 22) & 1
        rt2 = (x >> 10) & 31
        if simd:
            size = 4 << opc
        else:
            size = 8 if opc == 2 else 4
        imm = _sx((x >> 15) & 0x7f, 7) * size
        form = {0: "pair", 1: "pairpost", 2: "pair", 3: "pairpre"}[mode]
        return ("mem", bool(load), None if simd else rt, None if simd else rt2, rn, imm, size, form,
                bool(simd), opc == 1 and not simd, mode in (1, 3))
    if (x & 0x3b000000) == 0x18000000:                       # 读字面量
        return ("mem", True, None if simd else rt, None, None, 0, 4 << (x >> 30), "lit", bool(simd), False, False)
    if (x & 0x3f000000) == 0x08000000:                       # 独占/获取释放
        load, o2 = (x >> 22) & 1, (x >> 23) & 1
        rs, rt2 = (x >> 16) & 31, (x >> 10) & 31
        if load:
            return ("mem", True, rt, rt2 if (x >> 21) & 1 else None, rn, 0, 1 << (x >> 30), "excl", False, False, False)
        return ("mem", False, None, None if o2 else rs, rn, 0, 1 << (x >> 30), "excl", False, False, False)
    if (x & 0xbf9f0000) in (0x0c000000, 0x0d000000) or (x & 0xbf800000) in (0x0c800000, 0x0d800000):
        post = (x >> 23) & 1
        return ("mem", bool((x >> 22) & 1), None, None, rn, 0, 16, "multi", True, False, bool(post))
    return ("other", frozenset((rt,)) if rt != 31 else frozenset())


def reencode(x, d, new_off):
    """把访存/加减法指令的偏移立即数换成 new_off（字节，负的就是减）。放不下返回 None。"""
    kind = d[0]
    if kind == "addi":
        if d[5]:
            return None
        x, new_off = x & ~(0xfff << 10) & ~(1 << 22) & ~(1 << 30) | (new_off < 0) << 30, abs(new_off)      # 挪到了基址前面：换成 sub
        if new_off < 0x1000:
            return x | new_off << 10
        if new_off & 0xfff == 0 and new_off >> 12 < 0x1000:
            return x | 1 << 22 | new_off >> 12 << 10
        return None
    if kind != "mem":
        return None
    form, size = d[7], d[6]
    if form == "uimm":
        if new_off < 0 or new_off % size or new_off // size > 0xfff:
            return None
        return (x & ~(0xfff << 10)) | ((new_off // size) << 10)
    if form in ("imm9", "pre", "post"):
        if not -256 <= new_off <= 255:
            if form == "imm9" and not x >> 10 & 3 and new_off >= 0 and new_off % size == 0 and new_off // size < 0x1000:      # ldur/stur 放不下：换成等价的 ldr/str
                return x & ~(0xfff << 10) | 1 << 24 | new_off // size << 10
            return None
        return (x & ~(0x1ff << 12)) | ((new_off & 0x1ff) << 12)
    if form in ("pair", "pairpre", "pairpost"):
        if new_off % size or not -64 <= new_off // size <= 63:
            return None
        return (x & ~(0x7f << 15)) | (((new_off // size) & 0x7f) << 15)
    return None


def to_unscaled(x, d, new_off):
    """uimm 形式放不下（对不齐）时，若 -256..255 内可改成 ldur/stur 等价形式。只给通用/SIMD 单寄存器访问用。"""
    if d[0] != "mem" or d[7] != "uimm" or not -256 <= new_off <= 255:
        return None
    # size(31:30) 111 V 00 opc imm9 00 Rn Rt：把 bit 24 清零（unsigned → unscaled），imm12 换成 imm9
    base = x & ~(1 << 24) & ~(0xfff << 10)
    return base | ((new_off & 0x1ff) << 12)


def chain_words(x, d, path, scratch):
    """字段搬进了对象指着的另一块内存：path = (指针偏移, …, 最后的偏移)，逐级取指针再访问。读内存、取地址拿目标寄存器当中转，写内存用 scratch。"""
    *hops, last = path
    spill = False
    if d[0] == "addi":
        _, rd, rn, _, sub, s_, sf = d
        if sub or s_ or not sf or 31 in (rd, rn):
            return None
        via, tail = rd, 0x91000000 | last << 10 | rd << 5 | rd
    elif d[0] == "mem" and d[7] == "uimm" and d[4] not in (None, 31) and last % d[6] == 0:
        rn, via = d[4], d[2] if d[1] and isinstance(d[2], int) and d[2] != 31 and not x >> 26 & 1 else scratch
        spill = via is None                                                       # 附近没有空闲寄存器：借一个，用完从栈里取回
        if spill:
            via = next(r for r in (16, 17, 15) if r not in (rn, d[2], d[3]))
        tail = x & ~(0xfff << 10) & ~(31 << 5) | last // d[6] << 10 | via << 5
    else:
        return None
    out = []
    if spill:
        out.append(0xf81f0fe0 | via)                                              # str via, [sp, #-16]!
    for hop in hops:
        out.append(0xf9400000 | hop // 8 << 10 | rn << 5 | via)
        rn = via
    return out + [tail] + ([0xf84107e0 | via] if spill else [])                   # ldr via, [sp], #16


def tramp_words(x, d, new_off, scratch):
    """偏移放不进原指令（add 立即数 >0xfff、q 寄存器对不齐 16、ldrb/strb 超 0xfff 等）：
    返回替代指令序列（不含跳回；放进跳板，原处换成 b 跳板）。add 形式不要临时寄存器；访存形式用 scratch（调用方保证它在附近没用过）。
    前变址直接改基址；成对访问先算好地址再从 +0 访问。sp 基址、后变址不处理，返回 None。"""
    def add(rd, rn, imm, shifted=False):
        return 0x91000000 | (1 << 22 if shifted else 0) | (imm << 10) | (rn << 5) | rd
    if new_off < 0:
        return None
    hi, lo = new_off >> 12, new_off & 0xfff
    if hi >= 0x1000:
        return None
    if d[0] == "addi":
        _, rd, rn, imm, sub, s_, sf = d
        if sub or s_ or not sf or rn == 31 or rd == 31:
            return None
        out = [add(rd, rn, hi, True)] if hi else []
        if lo or not hi:
            out.append(add(rd, rd if hi else rn, lo))
        return out
    if d[0] == "mem" and d[7] == "pre" and d[4] not in (None, 31, d[2]):       # 前变址：先把基址加上去，再从 +0 访问
        rn = d[4]
        return ([add(rn, rn, hi, True)] if hi else []) + ([add(rn, rn, lo)] if lo else []) + [x & 0xffc003ff | 1 << 24]
    if d[0] == "mem" and d[7] == "pair" and d[4] not in (None, 31):
        via = d[2] if d[1] and d[2] not in (None, 31) else scratch                # 读：拿第一个目标寄存器放地址
        if via is None:
            return None
        return ([add(via, d[4], hi, True)] if hi else []) + ([add(via, via if hi else d[4], lo)] if lo or not hi else []) + [x & ~(0x7f << 15) & ~(31 << 5) | via << 5]
    if d[0] != "mem" or d[7] != "uimm" or d[4] in (None, 31):
        return None
    if scratch is None:                                       # 附近没有空闲临时寄存器：临时把基址寄存器挪过去再挪回来（不改标志位；基址不能同时是被加载的目标）
        rn = d[4]
        if rn in (d[2], d[3]):
            return None
        mem = (x & ~(0xfff << 10))
        out = ([add(rn, rn, hi, True)] if hi else []) + ([add(rn, rn, lo)] if lo else []) + [mem]
        sub = lambda imm, sh: 0xd1000000 | (1 << 22 if sh else 0) | (imm << 10) | (rn << 5) | rn
        return out + ([sub(lo, False)] if lo else []) + ([sub(hi, True)] if hi else [])
    out = [add(scratch, d[4], hi, True)] if hi else []
    if lo or not hi:
        out.append(add(scratch, scratch if hi else d[4], lo))
    out.append((x & ~(0x1f << 5) & ~(0xfff << 10)) | (scratch << 5))
    return out
