"""ARMv8.1 LSE 原子指令（A8 是 v8.0，没有）→ LL/SC 跳板；RCPC 的 LDAPR → LDAR（原地）。

跳板：原位置改成 b 跳板，跳板执行完 b 回下一条。用 LDAXR/STLXR（获取+释放，比原指令序更强）。
临时寄存器从 x9–x17 里挑与原操作数不冲突的四个，先压栈（sp 先减再写，中断不会踩到）；会改 NZCV 的
（CAS 比较、min/max）先存后恢复。CASP 用 LDAXP/STLXP。不支持：基址是 sp、byte/half 的有符号 min/max。
"""
M32 = 0xffffffff


def _ldaxr(size, rn, rt):
    return 0x085ffc00 | (size << 30) | (rn << 5) | rt


def _stlxr(size, rs, rn, rt):
    return 0x0800fc00 | (size << 30) | (rs << 16) | (rn << 5) | rt


def _mov(rd, rm, x64):
    return (0xaa0003e0 if x64 else 0x2a0003e0) | (rm << 16) | rd


def _cmp(rn, rm, x64):
    return (0xeb00001f if x64 else 0x6b00001f) | (rm << 16) | (rn << 5)


def _rel(pc, target, bits, shift=5):
    d = (target - pc) >> 2
    if not -(1 << (bits - 1)) <= d < (1 << (bits - 1)):
        raise ValueError("跳板内分支越界")
    return (d & ((1 << bits) - 1)) << shift


def _uxt(rd, rn, size):           # 零扩展到 32 位：and wd, wn, #0xff / #0xffff
    return (0x12001c00 if size == 0 else 0x12003c00) | (rn << 5) | rd


ALU = {0: 0x8b000000, 1: 0x8a200000, 2: 0xca000000, 3: 0xaa000000}      # add / bic(clr) / eor / orr
MINMAX = {4: 0xc, 5: 0xb, 6: 0x8, 7: 0x3}                               # smax GT / smin LT / umax HI / umin LO


def classify(w):
    if w & 0x3f200c00 == 0x38200000:
        return "amo"
    if w & 0x3fa07c00 == 0x08a07c00:
        return "cas"
    if w & 0xbfa07c00 == 0x08207c00:
        return "casp"
    if w & 0x3ffffc00 == 0x38bfc000:
        return "ldapr"
    if w & 0x3f200c00 == 0x19000000:
        return "rcpc2"
    return None


def inplace(w):
    """能原地替换的：LDAPR → LDAR。"""
    if classify(w) == "ldapr":
        return 0x08dffc00 | (w & 0xc0000000) | (w & 0x3ff)
    return None


def trampoline(w, at, back):
    """w：原指令；at：跳板地址；back：返回地址。返回跳板指令字列表。"""
    kind = classify(w)
    size, rs, rn, rt = w >> 30, (w >> 16) & 31, (w >> 5) & 31, w & 31
    if kind not in ("amo", "cas", "casp") or rn == 31:
        raise ValueError(f"不支持的原子指令 {w:#010x}")
    if kind == "casp":
        return _casp(w, at, back)
    x64 = size == 3
    pool = [r for r in range(9, 18) if r not in (rs, rt, rn)]
    t0, t1, t2, t3 = pool[:4]                       # 旧值 / 新值 / 状态 / 标志
    out = [0xa9be0000 | (t1 << 10) | (31 << 5) | t0,                # stp t0, t1, [sp, #-32]!
           0xa9010000 | (t3 << 10) | (31 << 5) | t2,                # stp t2, t3, [sp, #16]
           0xd53b4200 | t3]                                         # mrs t3, nzcv
    loop = at + 4 * len(out)
    if kind == "amo":
        o3, opc = (w >> 15) & 1, (w >> 12) & 7
        out.append(_ldaxr(size, rn, t0))
        if o3:                                                       # SWP：新值 = rs
            src = rs
        elif opc in ALU:
            out.append(ALU[opc] | (rs << 16) | (t0 << 5) | t1)
            src = t1
        else:
            if size < 2 and opc in (4, 5):
                raise ValueError("byte/half 有符号 min/max 未实现")
            if size < 2:
                out.append(_uxt(t1, rs, size))
                out.append(_cmp(t0, t1, False))
                out.append(0x1a800000 | (t1 << 16) | (MINMAX[opc] << 12) | (t0 << 5) | t1)
            else:
                out.append(_cmp(t0, rs, x64))
                out.append((0x9a800000 if x64 else 0x1a800000) | (rs << 16) | (MINMAX[opc] << 12)
                           | (t0 << 5) | t1)
            src = t1
        out.append(_stlxr(size, t2, rn, src))
        pc = at + 4 * len(out)
        out.append(0x35000000 | _rel(pc, loop, 19) | t2)             # cbnz t2, loop
        if rt != 31:
            out.append(_mov(rt, t0, x64))
    else:                                                            # CAS rs, rt, [rn]：相等才写 rt；rs = 旧值
        out.append(_ldaxr(size, rn, t0))
        if size < 2:
            out.append(_uxt(t1, rs, size))
            out.append(_cmp(t0, t1, False))
        else:
            out.append(_cmp(t0, rs, x64))
        bne = len(out)
        out.append(None)
        out.append(_stlxr(size, t2, rn, rt))
        pc = at + 4 * len(out)
        out.append(0x35000000 | _rel(pc, loop, 19) | t2)
        skip = len(out)
        out.append(0x14000002)                                       # b +8（跳过 clrex）
        fail = at + 4 * len(out)
        out.append(0xd503305f)                                       # clrex
        out[bne] = 0x54000001 | _rel(at + 4 * bne, fail, 19)         # b.ne fail
        del skip
        out.append(_mov(rs, t0, x64))
    out += [0xd51b4200 | t3,                                         # msr nzcv, t3
            0xa9410000 | (t3 << 10) | (31 << 5) | t2,                # ldp t2, t3, [sp, #16]
            0xa8c20000 | (t1 << 10) | (31 << 5) | t0]                # ldp t0, t1, [sp], #32
    pc = at + 4 * len(out)
    out.append(0x14000000 | _rel(pc, back, 26, 0))
    return out


def _casp(w, at, back):
    """CASP rs, rs+1, rt, rt+1, [rn]：两字都等才写 rt 对；rs 对 = 旧值。"""
    x64 = bool(w >> 30 & 1)
    rs, rn, rt = (w >> 16) & 31, (w >> 5) & 31, w & 31
    pool = [r for r in range(9, 18) if r not in (rs, rs + 1, rt, rt + 1, rn)]
    t0, t1, t2, t3 = pool[:4]
    sz = int(x64) << 30
    out = [0xa9be0000 | (t1 << 10) | (31 << 5) | t0,
           0xa9010000 | (t3 << 10) | (31 << 5) | t2,
           0xd53b4200 | t3]
    loop = at + 4 * len(out)
    out.append(0x887f8000 | sz | (t1 << 10) | (rn << 5) | t0)                  # ldaxp t0, t1, [rn]
    out.append(_cmp(t0, rs, x64))
    out.append((0xfa400000 if x64 else 0x7a400000) | ((rs + 1) << 16) | (t1 << 5))   # ccmp t1, rs+1, #0, eq
    bne = len(out)
    out.append(None)
    out.append(0x88208000 | sz | (t2 << 16) | ((rt + 1) << 10) | (rn << 5) | rt)   # stlxp t2, rt, rt+1, [rn]
    pc = at + 4 * len(out)
    out.append(0x35000000 | _rel(pc, loop, 19) | t2)
    out.append(0x14000002)
    fail = at + 4 * len(out)
    out.append(0xd503305f)
    out[bne] = 0x54000001 | _rel(at + 4 * bne, fail, 19)
    out += [_mov(rs, t0, x64), _mov(rs + 1, t1, x64),
            0xd51b4200 | t3,
            0xa9410000 | (t3 << 10) | (31 << 5) | t2,
            0xa8c20000 | (t1 << 10) | (31 << 5) | t0]
    pc = at + 4 * len(out)
    out.append(0x14000000 | _rel(pc, back, 26, 0))
    return out
