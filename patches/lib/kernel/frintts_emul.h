#pragma once
#include <stdint.h>

/* FEAT_FRINTTS（ARMv8.5，A8/A8X 没有）：FRINT32Z/32X/64Z/64X，标量单、双精度和向量形式。
 * apple-m1 目标默认带这个扩展，预编译的 JavaScript（Bun 的 AOT）会直接用。
 * 舍入到整数；NaN、无穷、放不进 int32/int64 的结果变成最小的那个整数并报 IOC，结果不等于输入时报 IXC。
 * FZ=1 时非规格化数先当成零（IDC）。q 指向 q0，fpcr/fpsr 是线程的。已在 Apple 芯片上与硬件指令逐一对比。 */
static inline uint64_t frintts_one(uint64_t bits, int dbl, int is64, unsigned rm, uint32_t fpcr, uint32_t *fpsr)
{
    const unsigned mant = dbl ? 52 : 23, bias = dbl ? 1023 : 127, width = is64 ? 64 : 32;
    const uint64_t sign = bits & (dbl ? 1ull << 63 : 1ull << 31);
    const uint64_t frac_mask = (1ull << mant) - 1;
    const uint64_t lowest = (dbl ? 1ull << 63 : 1ull << 31) | (uint64_t)(bias + width - 1) << mant;
    unsigned e = (unsigned)(bits >> mant) & (dbl ? 0x7ff : 0xff);
    uint64_t f = bits & frac_mask;
    if (e == 0 && f && (fpcr >> 24 & 1)) {              /* FZ */
        *fpsr |= 1u << 7;
        return sign;
    }
    if (e == 0 && !f)
        return bits;
    if (e >= bias + width) {                             /* |x| ≥ 2^width，含 NaN 和无穷 */
        *fpsr |= 1;
        return lowest;
    }
    uint64_t r = bits;
    uint32_t inexact = 0;
    if (e < bias + mant) {                               /* 可能有小数部分 */
        uint64_t m = e ? f | 1ull << mant : f, whole, rest, half;
        unsigned shift = bias + mant - (e ? e : 1);     /* m / 2^shift */
        if (shift > mant + 1) {
            whole = 0, rest = 1, half = 2;               /* 0 < |x| < 1/2 */
        } else {
            whole = m >> shift, rest = m & ((1ull << shift) - 1), half = 1ull << (shift - 1);
        }
        int up = rm == 0 ? rest > half || (rest == half && (whole & 1))
               : rm == 1 ? rest && !sign : rm == 2 ? rest && sign : 0;
        whole += (uint64_t)up;
        inexact = rest ? 1u << 4 : 0;
        if (!whole) {
            *fpsr |= inexact;
            return sign;
        }
        unsigned top = 63 - (unsigned)__builtin_clzll(whole);
        r = sign | (uint64_t)(bias + top) << mant | ((whole << (mant - top)) & frac_mask);
        e = bias + top;
        f = r & frac_mask;
    }
    if (e > bias + width - 1 || (e == bias + width - 1 && !(sign && !f))) {
        *fpsr |= 1;
        return lowest;
    }
    *fpsr |= inexact;
    return r;
}

static inline int emulate_frintts(uint64_t *q, uint32_t w, uint32_t fpcr, uint32_t *fpsr)
{
    uint64_t *d = q + 2 * (w & 31), *n = q + 2 * (w >> 5 & 31), r[2] = {0, 0};
    uint32_t flags = 0;
    unsigned mode = fpcr >> 22 & 3;
    if ((w & 0xffbe7c00u) == 0x1e284000u) {
        int dbl = w >> 22 & 1;
        r[0] = frintts_one(dbl ? n[0] : (uint32_t)n[0], dbl, w >> 16 & 1, w >> 15 & 1 ? mode : 3, fpcr, &flags);
    } else if ((w & 0x9fbfec00u) == 0x0e21e800u) {
        int dbl = w >> 22 & 1, full = w >> 30 & 1;
        unsigned rm = w >> 29 & 1 ? mode : 3;
        if (dbl && !full)
            return 0;
        for (unsigned i = 0; i < (dbl ? 2u : full ? 4u : 2u); i++) {
            uint64_t v = dbl ? n[i] : n[i / 2] >> 32 * (i & 1) & 0xffffffffu;
            v = frintts_one(v, dbl, w >> 12 & 1, rm, fpcr, &flags);
            r[dbl ? i : i / 2] |= dbl ? v : v << 32 * (i & 1);
        }
    } else {
        return 0;
    }
    d[0] = r[0];
    d[1] = r[1];
    *fpsr |= flags;
    return 1;
}
