/* A64 解码，与 classes/rewrite_isa.py 的 decode 逐条一致。native.c 和 flow.c 共用。 */
#include <stdint.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t i64;

static i64 signed_field(u32 w, int bits, int low) {
    i64 v = w >> low & ((1u << bits) - 1);
    return v - (v >> (bits - 1) << bits);
}

typedef enum { OTHER, BL, B, BCOND, CBZ, TBZ, BLR, BR, RETURN, STOP, ADRP, ADR, ADDI, MOVR, MOVZ, MOVN, MOVK, ADDR, MEM } Op;
typedef enum { UIMM, IMM9, PRE, POST, PAIR, PAIRPRE, PAIRPOST, INDEX, LITERAL, EXCLUSIVE, MULTI } Form;
#define NONE 255                                                        /* 没有这个寄存器 */
typedef struct {
    u8 op, rd, rn, rm;                                                  /* MEM：rd = rt，rm = rt2 */
    u8 form, load, size, sub, flags, wide, hw, narrow;                  /* narrow：读出来要符号扩展 */
    u32 writes;                                                         /* 写哪些通用寄存器 */
    i64 value;                                                          /* 立即数、偏移、目标地址 */
} Ins;

static Ins decode_mem(u32 x) {
    u8 rt = x & 31, rn = x >> 5 & 31, simd = x >> 26 & 1, size = x >> 30, opc = x >> 22 & 3, scale, load;
    Ins d = {.op = MEM, .rd = simd ? NONE : rt, .rn = rn, .rm = NONE};
    int plain = (x & 0x3b000000) == 0x39000000, nine = (x & 0x3b200000) == 0x38000000, index = (x & 0x3b200c00) == 0x38200800;
    if (plain || nine || index) {
        int prefetch = !simd && size == 3 && opc == 2;
        if (prefetch && !index) return (Ins){.op = OTHER};
        scale = simd ? size | opc >> 1 << 2 : size, load = simd ? opc & 1 : opc != 0 && !prefetch;
        d.load = load, d.size = 1 << scale, d.narrow = !simd && !index && opc >= 2;
        if (plain) d.form = UIMM, d.value = (i64)(x >> 10 & 0xfff) << scale;
        else if (index) d.form = INDEX, d.value = x >> 16 & 31;
        else d.form = (Form[]){IMM9, POST, IMM9, PRE}[x >> 10 & 3], d.value = signed_field(x, 9, 12);
    } else if ((x & 0x3b200c00) == 0x38200000) {
        return (Ins){.op = OTHER, .writes = rt != 31 ? 1u << rt : 0};
    } else if ((x & 0x3a000000) == 0x28000000) {
        d.size = simd ? 4 << size : size == 2 ? 8 : 4, d.load = opc & 1, d.rm = simd ? NONE : x >> 10 & 31, d.narrow = !simd && size == 1;
        d.value = signed_field(x, 7, 15) * d.size, d.form = (Form[]){PAIR, PAIRPOST, PAIR, PAIRPRE}[x >> 23 & 3];
    } else if ((x & 0x3b000000) == 0x18000000) {
        d.load = 1, d.rn = NONE, d.size = 4 << size, d.form = LITERAL;
    } else if ((x & 0x3f000000) == 0x08000000) {
        d.form = EXCLUSIVE, d.size = 1 << size, d.load = opc & 1;
        if (d.load) d.rm = x >> 21 & 1 ? x >> 10 & 31 : NONE;
        else d.rd = NONE, d.rm = x >> 23 & 1 ? NONE : x >> 16 & 31;
    } else if ((x & 0xbf9f0000) == 0x0c000000 || (x & 0xbf9f0000) == 0x0d000000 || (x & 0xbf800000) == 0x0c800000 || (x & 0xbf800000) == 0x0d800000) {
        d.form = MULTI, d.size = 16, d.load = opc & 1, d.rd = NONE;
    } else {
        return (Ins){.op = OTHER, .writes = rt != 31 ? 1u << rt : 0};
    }
    if (d.load) d.writes = (d.rd != NONE ? 1u << d.rd : 0) | (d.rm != NONE ? 1u << d.rm : 0);
    return d;
}

static Ins decode(u32 x, u64 pc) {
    u8 rd = x & 31, rn = x >> 5 & 31, rm = x >> 16 & 31;
    u32 mine = 1u << rd, real = rd != 31 ? mine : 0;
    if ((x & 0x7c000000) == 0x14000000) return (Ins){.op = x >> 31 ? BL : B, .value = pc + signed_field(x, 26, 0) * 4};
    if ((x & 0xff000010) == 0x54000000) return (Ins){.op = BCOND, .value = pc + signed_field(x, 19, 5) * 4};
    if ((x & 0x7e000000) == 0x34000000) return (Ins){.op = CBZ, .rd = rd, .value = pc + signed_field(x, 19, 5) * 4};
    if ((x & 0x7e000000) == 0x36000000) return (Ins){.op = TBZ, .rd = rd, .value = pc + signed_field(x, 14, 5) * 4};
    if ((x & 0xfffffc1f) == 0xd63f0000) return (Ins){.op = BLR, .rn = rn};
    if ((x & 0xfffffc1f) == 0xd61f0000) return (Ins){.op = BR, .rn = rn};
    if ((x & 0xfffffc1f) == 0xd65f0000) return (Ins){.op = RETURN, .rn = rn};
    if ((x & 0xff000000) == 0xd4000000) return (Ins){.op = (x & 0xffe0001f) == 0xd4200000 || (x & 0xffe0001f) == 0xd4400000 ? STOP : OTHER};
    if (!(x & 0xffff0000)) return (Ins){.op = STOP};
    if ((x & 0xffc00000) == 0xd5000000) return (Ins){.op = OTHER, .writes = x >> 21 & 1 ? real : 0};
    if ((x & 0x1f000000) == 0x10000000) {
        i64 v = (x >> 29 & 3) | (i64)(x >> 5 & 0x7ffff) << 2;
        v -= v >> 20 << 21;
        return x >> 31 ? (Ins){.op = ADRP, .rd = rd, .writes = mine, .value = (pc & ~0xfffull) + v * 4096} : (Ins){.op = ADR, .rd = rd, .writes = mine, .value = pc + v};
    }
    if ((x & 0x1f000000) == 0x11000000)
        return (Ins){.op = ADDI, .rd = rd, .rn = rn, .sub = x >> 30 & 1, .flags = x >> 29 & 1, .wide = x >> 31, .writes = mine, .value = (x >> 10 & 0xfff) << (x >> 22 & 1 ? 12 : 0)};
    if ((x & 0x1f800000) == 0x12800000 && (x >> 29 & 3) != 1) {
        u8 opc = x >> 29 & 3, hw = x >> 21 & 3, wide = x >> 31;
        u64 v = x >> 5 & 0xffff;
        if (opc == 3) return (Ins){.op = MOVK, .rd = rd, .hw = hw, .wide = wide, .writes = mine, .value = v};
        v <<= 16 * hw;
        return (Ins){.op = opc ? MOVZ : MOVN, .rd = rd, .wide = wide, .writes = mine, .value = opc ? v : ~v & (wide ? ~0ull : 0xffffffffull)};
    }
    if ((x & 0x1c000000) == 0x10000000) return (Ins){.op = OTHER, .writes = (x & 0x1f800000) == 0x12000000 && (x >> 29 & 3) != 3 ? mine : real};
    if ((x & 0x1fe00000) == 0x1a400000) return (Ins){.op = OTHER};
    if ((x & 0x7fe0ffe0) == 0x2a0003e0) return (Ins){.op = MOVR, .rd = rd, .rn = rm, .rm = rm, .wide = x >> 31, .writes = mine};
    if ((x & 0x1f000000) == 0x0b000000)
        return (Ins){.op = ADDR, .rd = rd, .rn = rn, .rm = rm, .sub = x >> 30 & 1, .flags = x >> 29 & 1, .wide = x >> 31, .writes = mine};
    if ((x & 0x0e000000) == 0x0a000000) return (Ins){.op = OTHER, .writes = real};
    if ((x & 0x0a000000) == 0x08000000) return decode_mem(x);
    if ((x & 0x0e000000) == 0x0e000000) {
        u8 op = x >> 16 & 7;
        int general = ((x & 0x5f20fc00) == 0x1e200000 && op != 2 && op != 3 && op != 7) || ((x & 0x5f200000) == 0x1e000000 && op < 2) ||
                      ((x & 0xbfe08400) == 0x0e000400 && ((x >> 11 & 0xf) == 5 || (x >> 11 & 0xf) == 7));
        return (Ins){.op = OTHER, .writes = general ? real : 0};
    }
    return (Ins){.op = OTHER, .writes = real};
}
