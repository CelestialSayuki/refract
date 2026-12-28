// LZSS（内核、开机图用）压缩解压，LZFSE 解压。压缩数据后面要多留 8 字节可读。
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t i64;

static u32 load4(const u8 *p) { u32 v; memcpy(&v, p, 4); return v; }
static u64 load8(const u8 *p) { u64 v; memcpy(&v, p, 8); return v; }

// ---- LZSS：4096 字节窗口，匹配 3～18 字节，每 8 项前面一个标志字节 ----

enum { WINDOW = 4096, LONGEST = 18, REACH = WINDOW - LONGEST, HASH = 1 << 13 };

i64 lzss_decode(const u8 *src, i64 n, u8 *dst, i64 room) {
    const u8 *end = src + n;
    i64 out = 0;
    for (;;) {
        if (src >= end) return out;
        u32 flags = *src++;
        for (int bit = 0; bit < 8; bit++, flags >>= 1) {
            if (src >= end) return out;
            if (flags & 1) {
                if (out >= room) return -1;
                dst[out++] = *src++;
                continue;
            }
            if (src + 2 > end) return out;
            int length = (src[1] & 15) + 3, distance = (REACH + out - (src[0] | (src[1] & 0xf0) << 4)) & (WINDOW - 1);
            src += 2;
            if (!distance) distance = WINDOW;
            if (out + length > room) return -1;
            for (; length; length--, out++) dst[out] = out < distance ? ' ' : dst[out - distance];     // 窗口初值是空格
        }
    }
}

typedef struct {
    const u8 *src;
    i64 begin, end, n;
    u8 *flags, *data;           // 每项一个标志；字面 1 字节，匹配 2 字节
    i64 items;
} Part;

static int common(const u8 *a, const u8 *b, int limit) {
    int k = 0;
    if (limit == LONGEST) {
        u64 x = load8(a) ^ load8(b);
        if (x) return __builtin_ctzll(x) >> 3;
        x = load8(a + 8) ^ load8(b + 8);
        if (x) return 8 + (__builtin_ctzll(x) >> 3);
        k = 16;
    }
    while (k < limit && a[k] == b[k]) k++;
    return k;
}

static void *encode_part(void *arg) {
    Part *p = arg;
    const u8 *src = p->src;
    i64 *head = malloc(HASH * sizeof *head), previous[WINDOW];
    for (int i = 0; i < HASH; i++) head[i] = -WINDOW;
    u8 *flag = p->flags, *data = p->data;
#define INSERT(at) do { if ((at) + 3 <= p->n) { \
        u32 h = ((src[at] | src[(at) + 1] << 8 | (u32)src[(at) + 2] << 16) * 2654435761u) >> 19; \
        previous[(at) & (WINDOW - 1)] = head[h]; head[h] = (at); } } while (0)
    for (i64 i = p->begin > REACH ? p->begin - REACH : 0; i < p->begin; i++) INSERT(i);
    for (i64 i = p->begin; i < p->end;) {
        int limit = p->end - i < LONGEST ? (int)(p->end - i) : LONGEST, best = 2;
        i64 from = 0;
        if (limit > 2) {
            u32 h = ((src[i] | src[i + 1] << 8 | (u32)src[i + 2] << 16) * 2654435761u) >> 19;
            for (i64 j = head[h]; j >= 0 && i - j <= REACH; j = previous[j & (WINDOW - 1)]) {
                if (src[j + best] != src[i + best]) continue;
                int length = common(src + i, src + j, limit);
                if (length > best) { best = length; from = j; if (best == limit) break; }
            }
        }
        int step = 1;
        if (best > 2) {
            u32 position = (REACH + from) & (WINDOW - 1);
            *flag++ = 0;
            *data++ = position;
            *data++ = (position >> 4 & 0xf0) | (best - 3);
            step = best;
        } else {
            *flag++ = 1;
            *data++ = src[i];
        }
        for (; step; step--, i++) INSERT(i);
    }
    free(head);
    p->items = flag - p->flags;
    return 0;
}

// dst 至少 n + n / 8 + 1 字节
i64 lzss_encode(const u8 *src, i64 n, u8 *dst, int threads) {
    if (threads < 1 || n < 1 << 16) threads = 1;
    Part part[threads];
    pthread_t thread[threads];
    u8 *flags = malloc(n + 1), *data = malloc(2 * n + 2), *out = dst, *mask = 0;
    for (int t = 0; t < threads; t++) {
        i64 begin = n * t / threads;
        part[t] = (Part){src, begin, n * (t + 1) / threads, n, flags + begin, data + 2 * begin, 0};
        if (t) pthread_create(thread + t, 0, encode_part, part + t);
    }
    encode_part(part);
    int bit = 8;
    for (int t = 0; t < threads; t++) {
        if (t) pthread_join(thread[t], 0);
        const u8 *d = part[t].data;
        for (i64 i = 0; i < part[t].items; i++) {
            if (bit == 8) { mask = out++; *mask = 0; bit = 0; }
            if (part[t].flags[i]) *mask |= 1 << bit; else *out++ = *d++;
            *out++ = *d++;
            bit++;
        }
    }
    free(flags);
    free(data);
    return out - dst;
}

// ---- LZFSE ----

static const u8 L_BITS[20] = {[16] = 2, 3, 5, 8}, M_BITS[20] = {[16] = 3, 5, 8, 11};
static const int L_BASE[20] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 20, 28, 60};
static const int M_BASE[20] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 24, 56, 312};

typedef struct { u8 total, extra; int16_t delta; int base; } Entry;
typedef struct { const u8 *base; i64 bit; } Bits;                       // 从末尾往前读

static u64 pull(Bits *s, int count) {
    s->bit -= count;
    if (s->bit < 0) { s->bit = -(1 << 20); return 0; }                    // 读过头：调用者最后看 bit
    return load8(s->base + (s->bit >> 3)) >> (s->bit & 7) & ((1ull << count) - 1);
}

static int table(Entry *t, int states, const u16 *freq, int symbols, const u8 *extra, const int *base) {
    int used = 0;
    for (int i = 0; i < symbols; i++) {
        int f = freq[i];
        if (!f) continue;
        if ((used += f) > states) return -1;
        int k = __builtin_clz(f) - __builtin_clz(states), first = (2 * states >> k) - f;
        for (int j = 0; j < f; j++, t++) {
            int bits = j < first ? k : k - 1;
            *t = (Entry){bits + (extra ? extra[i] : 0), extra ? extra[i] : 0,
                         j < first ? ((f + j) << k) - states : (j - first) << (k - 1), base ? base[i] : i};
        }
    }
    return 0;
}

static int next(const Entry *t, int *state, Bits *s) {
    const Entry *e = t + *state;
    u64 v = pull(s, e->total);
    *state = e->delta + (int)(v >> e->extra);
    return e->base + (int)(v & ((1u << e->extra) - 1));
}

i64 lzfse_decode(const u8 *src, i64 n, u8 *dst, i64 room) {
    u8 d_bits[64];
    int d_base[64];
    for (int i = 0, at = 0; i < 64; i++) { d_bits[i] = i / 4; d_base[i] = at; at += 1 << i / 4; }
    Entry lt[64], mt[64], dt[256], ct[1024];
    memset(lt, 0, sizeof lt); memset(mt, 0, sizeof mt); memset(dt, 0, sizeof dt); memset(ct, 0, sizeof ct);
    u8 *literals = malloc(40000);
    const u8 *end = src + n;
    i64 out = 0, result = -1;
    while (end - src >= 4) {
        u32 magic = load4(src);
        if (magic == 0x24787662) { result = out; break; }               // bvx$
        if (magic == 0x2d787662) {                                      // bvx-：没压缩
            if (end - src < 8) break;
            i64 size = load4(src + 4);
            if (size > end - src - 8 || size > room - out) break;
            memcpy(dst + out, src + 8, size);
            src += 8 + size;
            out += size;
            continue;
        }
        if (magic != 0x32787662 || end - src < 32) break;               // bvx2；别的（bvx1、bvxn）这里用不到
        u64 a = load8(src + 8), b = load8(src + 16), c = load8(src + 24);
        i64 n_literals = a & 0xfffff, literal_bytes = a >> 20 & 0xfffff, matches = a >> 40 & 0xfffff, match_bytes = b >> 40 & 0xfffff;
        i64 header = c & 0xffffffff;
        if (n_literals > 40000 || header < 32 || header + literal_bytes + match_bytes > end - src) break;

        u16 freq[360] = {0};
        if (header > 32) {
            i64 bit = 32 * 8;
            for (int i = 0; i < 360; i++) {
                static const u8 size[8] = {2, 3, 2, 5, 2, 3, 2, 0}, value[8] = {0, 2, 1, 0, 0, 3, 1, 0};
                u32 v = load4(src + (bit >> 3)) >> (bit & 7);
                int low = v & 7;
                if (low == 7) {
                    int wide = v >> 3 & 1;
                    freq[i] = wide ? 24 + (v >> 4 & 0x3ff) : 8 + (v >> 4 & 15);
                    bit += wide ? 14 : 8;
                } else {
                    freq[i] = low == 3 ? 4 + (v >> 3 & 3) : value[low];
                    bit += size[low];
                }
            }
            if ((bit + 7) >> 3 != header) break;
        }
        if (table(lt, 64, freq, 20, L_BITS, L_BASE) || table(mt, 64, freq + 20, 20, M_BITS, M_BASE)
            || table(dt, 256, freq + 40, 64, d_bits, d_base) || table(ct, 1024, freq + 104, 256, 0, 0)) break;

        src += header;
        Bits s = {src, literal_bytes * 8 + (int)(a >> 60 & 7) - 7};
        int state[4] = {b & 1023, b >> 10 & 1023, b >> 20 & 1023, b >> 30 & 1023};
        for (i64 i = 0; i < n_literals; i++) literals[i] = next(ct, state + (i & 3), &s);
        if (s.bit < 0) break;
        src += literal_bytes;

        s = (Bits){src, match_bytes * 8 + (int)(b >> 60 & 7) - 7};
        int l = c >> 32 & 1023, m = c >> 42 & 1023, d = c >> 52 & 1023, distance = 0;
        if (l > 63 || m > 63 || d > 255) break;
        const u8 *literal = literals, *last = literals + n_literals;
        for (; matches; matches--) {
            int L = next(lt, &l, &s), M = next(mt, &m, &s), D = next(dt, &d, &s);
            if (D) distance = D;
            if (s.bit < 0 || L > last - literal || L + M > room - out || (M && (!distance || distance > out + L))) break;
            memcpy(dst + out, literal, L);
            literal += L;
            out += L;
            u8 *to = dst + out;
            if (distance >= M) memcpy(to, to - distance, M);
            else for (int k = 0; k < M; k++) to[k] = to[k - distance];
            out += M;
        }
        if (matches) break;
        src += match_bytes;
    }
    free(literals);
    return result;
}
