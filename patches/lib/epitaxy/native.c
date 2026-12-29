/* Epitaxy 与 classes 最热的内层循环。语义与 Python 版逐条一致：
 *   blocks    = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
 *   score     = match.similarity（多重集上界 < 0.4 直接返回上界，否则 ratio）
 *   sweep     = 按控制流切函数
 * 函数特征放在 Store 里（每个函数一行），批量接口用多线程。由 native.py 编译和调用。 */
#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#include "decode.h"

#define KINDS 256                                                       /* 指令按哈希分成这么多类 */
#define NOP 0xd503201fu
#define RET 0xd65f03c0u

/* ---------------------------------------------------------------- 多线程：按下标抢活 */

typedef void (*Work)(void *ctx, i64 index, void **scratch);
typedef struct { Work work; void *ctx; i64 n, grain; atomic_llong next; void (*drop)(void *); } Job;

static void *worker(void *arg) {
    Job *job = arg;
    void *scratch = NULL;
    for (i64 at; (at = atomic_fetch_add(&job->next, job->grain)) < job->n;)
        for (i64 i = at; i < at + job->grain && i < job->n; i++) job->work(job->ctx, i, &scratch);
    if (scratch) job->drop(scratch);
    return NULL;
}

static void parallel(Work work, void *ctx, i64 n, i64 grain, int threads, void (*drop)(void *)) {
    Job job = {work, ctx, n, grain, 0, drop};
    pthread_t t[64];
    i64 want = (n + grain - 1) / grain;
    int extra = (int)(want < threads ? want : threads) - 1, started = 0;
    for (int i = 0; i < extra && i < 64; i++) started += !pthread_create(&t[started], NULL, worker, &job);
    worker(&job);
    for (int i = 0; i < started; i++) pthread_join(t[i], NULL);
}

/* ---------------------------------------------------------------- 序列对齐 */

typedef struct { i64 i, j, n; } Block;
typedef struct { i64 alo, ahi, blo, bhi; } Range;
typedef struct {
    u32 *row[2]; i64 width;
    Range *todo; i64 todo_cap;
    Block *found; i64 found_cap, count;
    i64 *head, *next; i64 head_cap, next_cap;               /* 稀疏路径：值 v 在 b 里的下标是 next[head[v]..head[v+1])，升序 */
    i64 *len[2], *touched[2]; i64 len_cap;
    const void *pattern; i64 *slot, slot_cap, slots, *key, key_cap;      /* common：左边那个函数每种指令出现的位置 */
    u64 *mask, *state; i64 mask_cap, state_cap;
} Matcher;

static void *grow(void *p, i64 *cap, i64 want, i64 size) {
    if (want <= *cap) return p;
    *cap = want * 2 + 64;
    return realloc(p, *cap * size);
}

static void matcher_free(void *p) {
    Matcher *m = p;
    free(m->row[0]); free(m->row[1]); free(m->todo); free(m->found); free(m->head); free(m->next);
    free(m->len[0]); free(m->len[1]); free(m->touched[0]); free(m->touched[1]);
    free(m->slot); free(m->key); free(m->mask); free(m->state); free(m);
}

/* 稠密：逐行算“以 (i,j) 结尾的相等长度”，内层循环无分支，编译成 NEON。取第一个达到最大长度的 (i,j)，与 difflib 相同。 */
static Block longest_dense(Matcher *m, const u32 *a, const u32 *b, Range r) {
    i64 n = r.bhi - r.blo, limit = r.ahi - r.alo < n ? r.ahi - r.alo : n;
    const u32 *bb = b + r.blo;
    u32 *old = m->row[0], *now = m->row[1], best = 0;
    Block out = {r.alo, r.blo, 0};
    memset(old, 0, (n + 1) * 4);
    now[0] = 0;
    for (i64 i = r.alo; i < r.ahi; i++) {
        u32 x = a[i], top = 0;
        for (i64 j = 0; j < n; j++) {
            u32 k = (old[j] + 1) & -(u32)(bb[j] == x);
            now[j + 1] = k;
            top = k > top ? k : top;
        }
        if (top > best) {
            i64 j = 0;
            while (now[j + 1] != top) j++;
            best = top;
            out = (Block){i - top + 1, r.blo + j - top + 1, top};
            if (best == limit) break;
        }
        u32 *t = old; old = now; now = t;
        now[0] = 0;
    }
    return out;
}

/* 稀疏：长序列用。a、b 是紧凑编号。 */
static Block longest_sparse(Matcher *m, const u32 *a, Range r) {
    Block out = {r.alo, r.blo, 0};
    i64 *old = m->len[0], *now = m->len[1], *oldt = m->touched[0], *nowt = m->touched[1], oldn = 0;
    for (i64 i = r.alo; i < r.ahi; i++) {
        i64 nown = 0;
        i64 at = m->head[a[i]], end = m->head[a[i] + 1];
        for (i64 hi = end; at < hi;) { i64 mid = (at + hi) / 2; if (m->next[mid] < r.blo) at = mid + 1; else hi = mid; }
        for (i64 j; at < end && (j = m->next[at]) < r.bhi; at++) {
            i64 k = old[j] + 1;                              /* old[j] 是 j-1 处的长度 */
            now[j + 1] = k;
            nowt[nown++] = j + 1;
            if (k > out.n) out = (Block){i - k + 1, j - k + 1, k};
        }
        for (i64 t = 0; t < oldn; t++) old[oldt[t]] = 0;
        i64 *s = old; old = now; now = s;
        s = oldt; oldt = nowt; nowt = s;
        oldn = nown;
    }
    for (i64 t = 0; t < oldn; t++) old[oldt[t]] = 0;
    return out;
}

static int by_position(const void *x, const void *y) {
    const Block *p = x, *q = y;
    return p->i != q->i ? (p->i < q->i ? -1 : 1) : (p->j > q->j) - (p->j < q->j);
}

/* 结果在 m->found[0..count)，不含末尾的 (la, lb, 0)。ids>0 表示 a、b 是 0..ids-1 的紧凑编号，可走稀疏路径。 */
static void run_blocks(Matcher *m, const u32 *a, i64 la, const u32 *b, i64 lb, i64 ids, int merge) {
    m->count = 0;
    if (!la || !lb) return;
    if (la == lb && !memcmp(a, b, la * 4)) {
        m->found = grow(m->found, &m->found_cap, 1, sizeof(Block));
        m->found[m->count++] = (Block){0, 0, la};
        return;
    }
    int sparse = ids && la > 256 && lb > 256;
    if (sparse) {
        m->head = grow(m->head, &m->head_cap, ids + 2, 8);
        m->next = grow(m->next, &m->next_cap, lb, 8);
        if (lb + 1 > m->len_cap) {
            for (int k = 0; k < 2; k++) {
                free(m->len[k]); free(m->touched[k]);
                m->len[k] = calloc(lb + 1, 8);
                m->touched[k] = malloc((lb + 1) * 8);
            }
            m->len_cap = lb + 1;
        }
        memset(m->head, 0, (ids + 2) * 8);
        for (i64 j = 0; j < lb; j++) m->head[b[j] + 2]++;
        for (i64 v = 2; v < ids + 2; v++) m->head[v] += m->head[v - 1];
        for (i64 j = 0; j < lb; j++) m->next[m->head[b[j] + 1]++] = j;
    } else if (lb + 1 > m->width) {
        m->width = lb + 64;
        for (int k = 0; k < 2; k++) free(m->row[k]), m->row[k] = malloc(m->width * 4);
    }
    i64 depth = 0;
    m->todo = grow(m->todo, &m->todo_cap, 2, sizeof(Range));
    m->todo[depth++] = (Range){0, la, 0, lb};
    while (depth) {
        Range r = m->todo[--depth];
        Block x = sparse ? longest_sparse(m, a, r) : longest_dense(m, a, b, r);
        if (!x.n) continue;
        m->found = grow(m->found, &m->found_cap, m->count + 1, sizeof(Block));
        m->found[m->count++] = x;
        m->todo = grow(m->todo, &m->todo_cap, depth + 2, sizeof(Range));
        if (r.alo < x.i && r.blo < x.j) m->todo[depth++] = (Range){r.alo, x.i, r.blo, x.j};
        if (x.i + x.n < r.ahi && x.j + x.n < r.bhi) m->todo[depth++] = (Range){x.i + x.n, r.ahi, x.j + x.n, r.bhi};
    }
    if (!merge || !m->count) return;
    qsort(m->found, m->count, sizeof(Block), by_position);
    i64 out = 0;
    for (i64 k = 1; k < m->count; k++) {
        Block *p = &m->found[out], x = m->found[k];
        if (p->i + p->n == x.i && p->j + p->n == x.j) p->n += x.n;
        else m->found[++out] = x;
    }
    m->count = out + 1;
}

/* 紧凑编号的两个序列 → 匹配块，out 至少 3*(min(la,lb)+1) 个。返回块数。 */
i64 blocks(const u32 *a, i64 la, const u32 *b, i64 lb, i64 ids, i64 *out) {
    Matcher *m = calloc(1, sizeof *m);
    run_blocks(m, a, la, b, lb, ids, 1);
    i64 n = m->count;
    memcpy(out, m->found, n * sizeof(Block));
    matcher_free(m);
    return n;
}

/* ---------------------------------------------------------------- 切函数 */

/* known：已知起点下标（升序去重），末尾补 n。输出 (起, 止) 下标对，返回个数。 */
i64 sweep(const u32 *w, i64 n, const i64 *known, i64 *out) {
    i64 count = 0, k = 0, start = known[0];
    while (start < n) {
        while (known[k] <= start) k++;
        i64 limit = known[k], far = start, end = limit;
        for (i64 i = start; i < limit; i++) {
            u32 x = w[i];
            i64 target;
            int final = 0;
            if ((x & 0xfffffc1f) == 0xd65f0000 || (x & 0xfffffc1f) == 0xd61f0000 || (x & 0xffe0001f) == 0xd4200000) {
                final = 1;
            } else {
                if (x >> 26 == 5) target = i + signed_field(x, 26, 0), final = 1;
                else if ((x & 0x7e000000) == 0x36000000) target = i + signed_field(x, 14, 5);
                else if ((x & 0xff000010) == 0x54000000 || (x & 0x7e000000) == 0x34000000) target = i + signed_field(x, 19, 5);
                else continue;
                if (i < target && target < limit && target > far) far = target;
            }
            if (final && far <= i) { end = i + 1; break; }
        }
        out[2 * count] = start, out[2 * count + 1] = end, count++;
        while (end < limit && (w[end] == 0 || w[end] == NOP)) end++;
        start = end;
    }
    return count;
}

/* ---------------------------------------------------------------- 函数特征 */

static u32 mix(u32 x) { return (x ^ x >> 16) * 0x9e3779b1u >> 16; }      /* 操作码在高位、低位多半是 0：先折下来 */

typedef struct { u64 base; const u32 *w; i64 n; i64 module; } Chunk;
typedef struct { u64 target; u32 at; u8 kind; } Use;                    /* kind 1 = 调用，2 = 数据引用 */
typedef struct { u64 va; u32 n, uses; u32 *shape, *sorted; Use *use; u8 cold, full; u8 *kinds; } Row;
typedef struct { Chunk *chunks; i64 nchunks; Row *rows; i64 count, cap; } Store;

static u32 token(u32 w) {
    u32 out = w & 0xffe0fc00;
    if ((w & 0x7f80001f) == 0x7100001f) return w & 0xfffffc1f;             /* cmp 立即数：常量有意义 */
    if ((w & 0x7c000000) == 0x14000000) out = w & 0xfc000000;              /* b/bl */
    if ((w & 0x1f000000) == 0x10000000) out = w & 0x9f000000;              /* adr/adrp */
    if ((w & 0x7e000000) == 0x34000000 || (w & 0x7e000000) == 0x36000000) out = w & 0x7f000000;
    if ((w & 0xff000010) == 0x54000000) out = w & 0xff00000f;              /* b.cond */
    if ((w & 0x3b000000) == 0x39000000 || (w & 0x3a000000) == 0x28000000) out = w & 0xffc00000;     /* ldr/str、ldp/stp */
    if ((w & 0x1f000000) == 0x11000000) out = w & 0xff800000;              /* add/sub 立即数 */
    if ((w & 0x1f800000) == 0x12800000) out = w & 0xffffffe0;              /* movz/movn/movk */
    if ((w & 0xfffffc1f) == 0xd63f0000 || (w & 0xfffffc1f) == 0xd61f0000) out = w & 0xfffffc00;      /* blr/br */
    return out;
}

void tokens(const u32 *w, i64 n, u32 *out) { for (i64 i = 0; i < n; i++) out[i] = token(w[i]); }

static const Chunk *chunk_of(const Store *s, u64 va) {
    i64 lo = 0, hi = s->nchunks;
    while (lo < hi) { i64 mid = (lo + hi) / 2; if (s->chunks[mid].base <= va) lo = mid + 1; else hi = mid; }
    return lo && va < s->chunks[lo - 1].base + 4 * s->chunks[lo - 1].n ? &s->chunks[lo - 1] : NULL;
}

static int by_value(const void *x, const void *y) { u32 a = *(u32 *)x, b = *(u32 *)y; return (a > b) - (a < b); }

typedef struct { Store *store; const u64 *va, *end; i64 first; } Extract;

static void extract(void *ctx, i64 index, void **scratch) {
    Extract *e = ctx;
    u64 va = e->va[index], pages[32];
    const Chunk *c = chunk_of(e->store, va);
    Row *row = &e->store->rows[e->first + index];
    *row = (Row){.va = va};
    if (!c) return;
    i64 from = (va - c->base) / 4, to = (e->end[index] - c->base) / 4, n = (to < c->n ? to : c->n) - from;
    const u32 *w = c->w + from;
    if (n <= 0) return;
    u64 end = va + 4 * n;
    u32 have = 0, at = 0, uses = 0, ret = 0, jump = 0, call = 0;
    u32 *shape = malloc(n * 8 + KINDS);
    Use *use = malloc(n * sizeof(Use));
    for (i64 i = 0; i < n; i++) {
        u32 x = w[i], top = x >> 26, rn = x >> 5 & 31;
        u64 pc = va + 4 * i;
        if (x == NOP) continue;
        shape[at] = token(x);
        ret |= x == RET, jump |= top == 5, call |= top == 0x25;
        if (top == 5 || top == 0x25) {
            u64 target = pc + 4 * signed_field(x, 26, 0);
            if (top == 0x25 || target < va || target >= end) use[uses++] = (Use){target, at, 1};
        } else if ((x & 0x1f000000) == 0x10000000) {
            i64 imm = signed_field(x, 19, 5) * 4 | (x >> 29 & 3);
            if (x >> 31) pages[x & 31] = (pc & ~0xfffull) + ((u64)imm << 12), have |= 1u << (x & 31);
            else use[uses++] = (Use){pc + imm, at, 2};
        } else if ((x & 0x7fc00000) == 0x11000000 && have >> rn & 1) {
            use[uses++] = (Use){pages[rn] + (x >> 10 & 0xfff), at, 2};
        } else if ((x & 0x3b000000) == 0x39000000 && have >> rn & 1) {
            use[uses++] = (Use){pages[rn] + ((u64)(x >> 10 & 0xfff) << (x >> 30)), at, 2};
        }
        at++;
    }
    row->n = at, row->uses = uses, row->cold = n < 40 && !ret && !jump && call;
    row->shape = shape, row->sorted = shape + n;
    memcpy(row->sorted, shape, at * 4);
    qsort(row->sorted, at, 4, by_value);
    row->kinds = memset(shape + 2 * n, 0, KINDS);
    for (u32 i = 0; i < at; i++) {
        u8 *count = &row->kinds[mix(shape[i]) % KINDS];
        if (*count == 255) row->full = 1;                                /* 记不下了 */
        else ++*count;
    }
    row->use = realloc(use, (uses ? uses : 1) * sizeof(Use));
}

Store *store_new(const u64 *bases, const u32 *const *words, const i64 *sizes, const i64 *modules, i64 n) {
    Store *s = calloc(1, sizeof *s);
    s->chunks = malloc(n * sizeof(Chunk)), s->nchunks = n;
    for (i64 i = 0; i < n; i++) s->chunks[i] = (Chunk){bases[i], words[i], sizes[i], modules[i]};
    return s;
}

void store_free(Store *s) {
    for (i64 i = 0; i < s->count; i++) free(s->rows[i].shape), free(s->rows[i].use);
    free(s->rows); free(s->chunks); free(s);
}

/* 追加 n 个函数 [va, end)，返回第一个的行号。 */
i64 store_add(Store *s, const u64 *va, const u64 *end, i64 n, int threads) {
    i64 first = s->count;
    s->rows = grow(s->rows, &s->cap, first + n, sizeof(Row));
    Extract e = {s, va, end, first};
    parallel(extract, &e, n, 256, threads, NULL);
    s->count += n;
    return first;
}

/* 行 first.. 的使用总数；targets 非空时一并抄出目标地址与种类。write 时反过来写回目标地址（桩换成真正目标）。 */
i64 store_uses(Store *s, i64 first, u64 *targets, u8 *kinds, i64 *owner_row, int write) {
    i64 n = 0;
    for (i64 i = first; i < s->count; i++)
        for (u32 k = 0; k < s->rows[i].uses; k++, n++) {
            Use *u = &s->rows[i].use[k];
            if (write) u->target = targets[n];
            else if (targets) targets[n] = u->target, kinds[n] = u->kind, owner_row[n] = i;
        }
    return n;
}

void store_info(Store *s, i64 first, u32 *sizes, u8 *cold) {
    for (i64 i = first; i < s->count; i++) sizes[i - first] = s->rows[i].n, cold[i - first] = s->rows[i].cold;
}

const Row *store_row(const Store *s, i64 row) { return &s->rows[row]; }

/* 短函数（≤ short）的立即常量多重集不同 */
static int constants_differ(const Store *sa, i64 a, const Store *sb, i64 b, i64 most) {
    const Row *x = &sa->rows[a], *y = &sb->rows[b];
    if (x->n > most) return 0;
    u32 i = 0, j = 0;
    for (;;) {
        while (i < x->n && (x->sorted[i] & 0x1f800000) != 0x12800000) i++;
        while (j < y->n && (y->sorted[j] & 0x1f800000) != 0x12800000) j++;
        if (i == x->n || j == y->n) return i != x->n || j != y->n;
        if (x->sorted[i++] != y->sorted[j++]) return 1;
    }
}

/* ---------------------------------------------------------------- 相似度 */

/* 最长公共子序列的长度（按位并行，一次 64 条）。difflib 配上的不会比它多，用来提前淘汰；够不到 least 时给一个小于它的上界。 */
static i64 common(Matcher *m, const Row *a, const Row *b, i64 least) {
    i64 wide = (a->n + 63) / 64;
    if (m->pattern != a) {
        m->pattern = a;
        i64 want = 16, count = 0;
        while (want < 2 * (i64)a->n) want *= 2;
        m->slot = grow(m->slot, &m->slot_cap, want, 8);
        m->key = grow(m->key, &m->key_cap, a->n, 8);
        m->mask = grow(m->mask, &m->mask_cap, a->n * wide, 8);
        m->state = grow(m->state, &m->state_cap, wide, 8);
        m->slots = want;
        memset(m->slot, 0xff, want * 8);
        for (i64 i = 0; i < a->n; i++) {
            u32 x = a->shape[i], h = mix(x) & (want - 1);
            while (m->slot[h] >= 0 && m->key[m->slot[h]] != x) h = (h + 1) & (want - 1);
            if (m->slot[h] < 0) {
                memset(m->mask + count * wide, 0, wide * 8);
                m->key[count] = x, m->slot[h] = count++;
            }
            m->mask[m->slot[h] * wide + i / 64] |= 1ull << i % 64;
        }
    }
    u64 *v = m->state;
    memset(v, 0xff, wide * 8);
    for (i64 j = 0; j < b->n; j++) {
        if (j % 32 == 0 && j) {                                         /* 剩下的全配上也不够 */
            i64 most = b->n - j;
            for (i64 k = 0; k < wide; k++) most += __builtin_popcountll(~v[k]);
            if (most < least) return most;
        }
        u32 x = b->shape[j], h = mix(x) & (m->slots - 1);
        while (m->slot[h] >= 0 && m->key[m->slot[h]] != x) h = (h + 1) & (m->slots - 1);
        if (m->slot[h] < 0) continue;
        const u64 *at = m->mask + m->slot[h] * wide;
        u64 carry = 0;
        for (i64 k = 0; k < wide; k++) {
            u64 u = v[k] & at[k], sum = v[k] + u, more = sum < u;
            sum += carry, carry = more | (sum < carry);
            v[k] = sum | (v[k] - u);
        }
    }
    i64 same = 0;
    for (i64 k = 0; k < wide; k++) same += __builtin_popcountll(~v[k] & (k == wide - 1 && a->n % 64 ? (1ull << a->n % 64) - 1 : ~0ull));
    return same;
}

/* 按类别数出来的上界，多数到这里就淘汰了 */
static double roughly(const Row *a, const Row *b) {
    if (a->full && b->full) return 1;
    u32 most = 0;
    for (int k = 0; k < KINDS; k++) most += a->kinds[k] < b->kinds[k] ? a->kinds[k] : b->kinds[k];
    return 2.0 * most / (a->n + b->n);
}

static double similarity(Matcher *m, const Row *a, const Row *b, double floor) {
    if (!a->n || !b->n) return 0;
    double total = a->n + b->n;
    if (2.0 * (a->n < b->n ? a->n : b->n) / total < floor || (floor && roughly(a, b) < floor)) return 0;
    if (a->n == b->n && !memcmp(a->shape, b->shape, a->n * 4)) return 1;
    if (floor) {
        double upper = 2.0 * common(m, a, b, (i64)(floor * total / 2 - 1e-6)) / total;
        if (upper < floor) return upper;
    } else {
        u32 same = 0;
        for (u32 i = 0, j = 0; i < a->n && j < b->n;) {
            u32 x = a->sorted[i], y = b->sorted[j];
            same += x == y, i += x <= y, j += y <= x;
        }
        if (2.0 * same / total < 0.4) return 2.0 * same / total;
    }
    run_blocks(m, a->shape, a->n, b->shape, b->n, 0, 0);
    i64 hit = 0;
    for (i64 k = 0; k < m->count; k++) hit += m->found[k].n;
    return 2.0 * hit / total;
}

static Matcher *scratch_matcher(void **scratch) { return *scratch ? *scratch : (*scratch = calloc(1, sizeof(Matcher))); }

double score(const Store *a, const Store *b, i64 x, i64 y) {
    static _Thread_local Matcher *m;
    if (!m) m = calloc(1, sizeof *m);
    return similarity(m, &a->rows[x], &b->rows[y], 0);
}

/* ---------------------------------------------------------------- 指纹：到第一个 ret 为止，抹掉 b/bl/adrp 的偏移 */

static u32 plain(u32 w) {
    if ((w & 0x7c000000) == 0x14000000) return w & 0xfc000000;
    return (w & 0x9f000000) == 0x90000000 ? w & 0x9f00001f : w;
}

typedef struct { const u8 *a, *b; const i64 *x, *y; u64 *key; double *ratio; } Plain;

static void one_print(void *ctx, i64 i, void **scratch) {
    Plain *p = ctx;
    const u32 *w = (const u32 *)(p->a + p->x[i]);
    u64 lo = 0x243f6a8885a308d3ull, hi = 0x13198a2e03707344ull;
    p->key[2 * i] = p->key[2 * i + 1] = 0;
    if (p->x[i] < 0) return;
    for (int k = 0; k < 512; k++) {
        u32 x = plain(w[k]);
        lo = (lo ^ x) * 0x9e3779b97f4a7c15ull, lo ^= lo >> 32, hi = (hi + x) * 0xff51afd7ed558ccdull, hi ^= hi >> 29;
        if (w[k] != RET) continue;
        p->key[2 * i] = lo | 1, p->key[2 * i + 1] = hi;
        return;
    }
}

/* at[i]：函数在 data 里的位置（-1 = 没有），后面至少有 512 条。指纹两个 u64；512 条内没有 ret 的为 0。 */
void fingerprints(const u8 *data, const i64 *at, i64 n, u64 *key, int threads) {
    Plain p = {.a = data, .x = at, .key = key};
    parallel(one_print, &p, n, 256, threads, NULL);
}

static i64 skeleton(const u8 *data, i64 at, u32 *out) {
    const u32 *w = (const u32 *)(data + at);
    for (i64 k = 0; at >= 0 && k < 256; k++) {
        out[k] = plain(w[k]);
        if (w[k] == RET) return k + 1;
    }
    return at < 0 ? 0 : 256;
}

static void one_ratio(void *ctx, i64 i, void **scratch) {
    Plain *p = ctx;
    u32 a[256], b[256];
    i64 la = skeleton(p->a, p->x[i], a), lb = skeleton(p->b, p->y[i], b), hit = 0;
    Matcher *m = scratch_matcher(scratch);
    run_blocks(m, a, la, b, lb, 0, 0);
    for (i64 k = 0; k < m->count; k++) hit += m->found[k].n;
    p->ratio[i] = la + lb ? 2.0 * hit / (la + lb) : 1;
}

double ratio(const u8 *a, i64 x, const u8 *b, i64 y) {
    static _Thread_local void *scratch;
    double out;
    Plain p = {.a = a, .b = b, .x = &x, .y = &y, .ratio = &out};
    one_ratio(&p, 0, &scratch);
    return out;
}

/* 逐对给骨架（最多 256 条）的相似度 */
void ratios(const u8 *a, const i64 *x, const u8 *b, const i64 *y, i64 n, double *out, int threads) {
    Plain p = {.a = a, .b = b, .x = x, .y = y, .ratio = out};
    parallel(one_ratio, &p, n, 32, threads, matcher_free);
}

/* ---------------------------------------------------------------- 统一写法（twin.canon） */

typedef struct { u32 x; i64 at, offset; u32 killed; u8 moved; } Plainer;    /* 统一后的一条：原下标；moved 时 offset 是真正的偏移；killed 是前面省掉的 mov 写过的 */
typedef struct { Matcher m; Plainer *out[2]; u32 *token[2]; i64 *link; u8 *used; i64 cap; } Bench;

static Bench *bench(void **scratch, i64 n) {
    Bench *s = *scratch ? *scratch : (*scratch = calloc(1, sizeof(Bench)));
    if (n > s->cap) {
        s->cap = n * 2;
        for (int k = 0; k < 2; k++) s->out[k] = realloc(s->out[k], s->cap * sizeof(Plainer)), s->token[k] = realloc(s->token[k], s->cap * 4);
        s->link = realloc(s->link, s->cap * 8), s->used = realloc(s->used, s->cap);
    }
    return s;
}

static void bench_free(void *p) {
    Bench *s = p;
    for (int k = 0; k < 2; k++) free(s->out[k]), free(s->token[k]);
    free(s->link), free(s->used);
    Matcher *m = malloc(sizeof *m);
    *m = s->m, matcher_free(m), free(s);
}

static i64 canon(Bench *s, const u32 *w, i64 n, u64 address, Plainer *out) {
    struct { u64 value; i64 last; u8 known; } constant[32] = {0};
    struct { i64 page, where; u8 base, known; } pages[32] = {0};
    memset(s->used, 0, n);
    for (i64 i = 0; i < n; i++) {
        u32 x = w[i], new = x;
        Ins d = decode(x, address + 4 * i);
        i64 value = 0;
        int moved = 0, from = -1;
        if (d.op == ADDR && !d.sub && !d.flags && !(x >> 10 & 0x3f) && d.rn != 31) {
            if (constant[d.rm].known) from = d.rm, moved = 1, value = constant[from].value, new = 0x91000000 | (u32)d.rn << 5 | d.rd;
        } else if (d.op == MEM && d.form == INDEX && constant[d.value].known) {
            __int128 big = (__int128)constant[d.value].value * (x >> 12 & 1 ? d.size : 1);
            from = d.value, moved = 1, value = big > INT64_MAX ? INT64_MAX : (i64)big, new = (x & 0xffc003ff) | 1 << 24;
        } else if (d.op == MEM && d.form == IMM9 && !(x >> 10 & 3)) {
            moved = 1, value = d.value, new = (x & 0xffc003ff) | 1 << 24;
        }
        if (d.op == MEM && d.rn != NONE && pages[d.rn].known && (d.form == UIMM || d.form == PAIR || (d.form == IMM9 && !(x >> 10 & 3)))) {
            moved = 1, value = pages[d.rn].page + d.value, new = (new & ~0x3e0u) | (u32)pages[d.rn].base << 5;
            s->used[pages[d.rn].where] = 1;
        } else if (d.op == ADDI && !d.sub && !d.flags && !(x >> 22 & 1) && pages[d.rn].known) {
            moved = 1, value = pages[d.rn].page + d.value, new = 0x91000000 | (u32)pages[d.rn].base << 5 | d.rd;
            s->used[pages[d.rn].where] = 1;
        }
        if (moved && from >= 0) for (i64 k = constant[from].last; k >= 0; k = s->link[k]) s->used[k] = 1;
        out[i] = (Plainer){.x = new, .at = i, .offset = value, .killed = d.writes, .moved = moved};
        u32 gone = d.writes;
        int call = d.op == BL || d.op == BLR;
        for (int r = 0; r < 32; r++) {
            if (!pages[r].known) continue;
            if (gone >> r & 1 || gone >> pages[r].base & 1 || (call && (r < 19 || pages[r].base < 19))) pages[r].known = 0;
        }
        if (d.op == ADDI && !d.sub && !d.flags && x >> 22 & 1 && d.rn != 31 && d.rd != d.rn) pages[d.rd].known = 1, pages[d.rd].base = d.rn, pages[d.rd].page = d.value, pages[d.rd].where = i;
        if (d.op == MOVZ) {
            constant[d.rd].known = 1, constant[d.rd].value = d.value, constant[d.rd].last = i, s->link[i] = -1;
        } else if (d.op == MOVK && constant[d.rd].known) {
            constant[d.rd].value = (constant[d.rd].value & ~(0xffffull << 16 * d.hw)) | (u64)d.value << 16 * d.hw;
            s->link[i] = constant[d.rd].last, constant[d.rd].last = i;
        } else {
            for (int r = 0; r < 32; r++) if (gone >> r & 1) constant[r].known = 0;
        }
        if (call) for (int r = 0; r < 19; r++) constant[r].known = 0;
    }
    i64 count = 0;
    u32 pending = 0;
    for (i64 i = 0; i < n; i++) {
        if (s->used[i]) { pending |= out[i].killed; continue; }
        out[count] = out[i], out[count++].killed = pending, pending = 0;
    }
    return count;
}

/* ---------------------------------------------------------------- 一对函数里 this 的访问对着看（layouts.compare） */

typedef struct { i64 a, b, width; } Met;                                /* width -1：调用，a、b 是目标 */
typedef struct { const u32 *const *a, *const *b; const i64 *la, *lb; const u64 *va, *vb; const i64 *first; Met *out; i64 *count; double *weight; } Layouts;

/* 每条里 this 的用法：没有就 width = -2 */
static void uses(const Plainer *w, i64 n, u64 address, Met *out) {
    u32 this = 1;
    for (i64 i = 0; i < n; i++) {
        Ins d = decode(w[i].x, address + 4 * w[i].at);
        i64 offset = w[i].moved ? w[i].offset : d.value;
        this &= ~w[i].killed;
        out[i].width = -2;
        if (d.op == MEM) {
            if (d.rn != NONE && this >> d.rn & 1 && (d.form == UIMM || d.form == IMM9 || d.form == PAIR)) out[i].a = offset, out[i].width = d.size * (d.form == PAIR ? 2 : 1);
        } else if (d.op == ADDI && this >> d.rn & 1 && !d.sub && !d.flags) {
            if (offset && d.rd != d.rn) out[i].a = offset, out[i].width = 0;
        } else if ((d.op == BL || d.op == B) && this & 1) {
            out[i].a = d.value, out[i].width = -1;
        }
        if (d.op == BL || d.op == BLR) this &= ~0x7ffffu;
        else if (d.op == MOVR && d.wide && this >> d.rm & 1) this |= 1u << d.rd;
        else this &= ~d.writes;
    }
}

static void one_layout(void *ctx, i64 i, void **scratch) {
    Layouts *l = ctx;
    i64 la = l->la[i], lb = l->lb[i], hit = 0, n = 0;
    Bench *s = bench(scratch, (la > lb ? la : lb) + 1);
    la = canon(s, l->a[i], la, l->va[i], s->out[0]), lb = canon(s, l->b[i], lb, l->vb[i], s->out[1]);
    for (i64 k = 0; k < la; k++) s->token[0][k] = token(s->out[0][k].x);
    for (i64 k = 0; k < lb; k++) s->token[1][k] = token(s->out[1][k].x);
    run_blocks(&s->m, s->token[0], la, s->token[1], lb, 0, 1);
    Met *ua = malloc((la + lb + 1) * sizeof(Met)), *ub = ua + la, *out = l->out + l->first[i];
    uses(s->out[0], la, l->va[i], ua), uses(s->out[1], lb, l->vb[i], ub);
    for (i64 k = 0; k < s->m.count; k++) {
        Block b = s->m.found[k];
        hit += b.n;
        for (i64 t = 0; t < b.n; t++) {
            Met *x = &ua[b.i + t], *y = &ub[b.j + t];
            if (x->width != -2 && y->width != -2 && (x->width == -1) == (y->width == -1)) out[n++] = (Met){x->a, y->a, x->width};
        }
    }
    l->count[i] = n, l->weight[i] = pow((double)hit / (la > lb ? la : lb), 4);
    free(ua);
}

/* out：每对从 first[i] 起，最多 min(la, lb) 项。 */
void layouts(const u32 *const *a, const i64 *la, const u64 *va, const u32 *const *b, const i64 *lb, const u64 *vb, i64 n, const i64 *first, Met *out, i64 *count, double *weight, int threads) {
    Layouts l = {a, b, la, lb, va, vb, first, out, count, weight};
    parallel(one_layout, &l, n, 8, threads, bench_free);
}

/* 两列都递增、权重之和最大的一串（同样大取先出现的）。best、back 是 n 项的草稿，out 里是下标，倒着给。返回个数。 */
i64 heaviest(const double *a, const double *b, const double *weight, i64 n, double *best, i64 *back, i64 *out) {
    i64 last = 0, count = 0;
    for (i64 k = 0; k < n; k++) {
        double most = 0;
        back[k] = -1;
        for (i64 i = 0; i < k; i++) if (a[i] < a[k] && b[i] < b[k] && best[i] > most) most = best[i], back[k] = i;
        best[k] = weight[k] + most;
        if (best[k] > best[last]) last = k;
    }
    for (i64 k = n ? last : -1; k >= 0; k = back[k]) out[count++] = k;
    return count;
}

/* ---------------------------------------------------------------- 保序对齐 */

typedef struct { i64 i, j; double sim, margin; } Aligned;

static int close_to(double a, double b) { return fabs(a - b) <= 1e-8 + 1e-5 * fabs(b); }

/* 左 n 个、右 m 个，sims 是两两的相似度。输出若干 (左下标, 右下标, 相似度, 与次优的差)，返回个数。低于 floor 的相似度不影响任何结论，给个上界就行。 */
static i64 align(i64 n, i64 m, const double *sims, double floor, Aligned *out) {
    i64 w = m + 1, count = 0;
    double *t = calloc((n + 1) * w, 8);
    for (i64 i = n - 1; i >= 0; i--)
        for (i64 j = m - 1; j >= 0; j--) {
            double s = sims[i * m + j], best = t[(i + 1) * w + j], y = t[i * w + j + 1];
            if (y > best) best = y;
            y = t[(i + 1) * w + j + 1] + (s >= floor ? s : -1);
            t[i * w + j] = y > best ? y : best;
        }
    for (i64 i = 0, j = 0; i < n && j < m;) {
        double s = sims[i * m + j], here = t[i * w + j];
        if (s >= floor && close_to(here, t[(i + 1) * w + j + 1] + s)) {
            double rival = 0;
            for (i64 k = 0; k < m; k++) if (k != j && sims[i * m + k] > rival) rival = sims[i * m + k];
            for (i64 k = 0; k < n; k++) if (k != i && sims[k * m + j] > rival) rival = sims[k * m + j];
            out[count++] = (Aligned){i, j, s, s - rival};
            i++, j++;
        } else if (close_to(here, t[(i + 1) * w + j])) i++;
        else j++;
    }
    free(t);
    return count;
}

/* ---------------------------------------------------------------- 投票 */

/* 第 p 对函数对齐后，同一位置的调用目标、数据引用各成一票，按出现顺序写到 out[p]（调用先于引用，与逐条处理一致）。 */
typedef struct { u64 x, y; i64 kind; } Vote;
typedef struct { const Store *a, *b; const i64 *x, *y; Vote **out; i64 *counts; } Votes;

static void one_vote(void *ctx, i64 p, void **scratch) {
    Votes *v = ctx;
    const Row *a = &v->a->rows[v->x[p]], *b = &v->b->rows[v->y[p]];
    v->counts[p] = 0, v->out[p] = NULL;
    if (!a->uses || !b->uses) return;
    Matcher *m = scratch_matcher(scratch);
    run_blocks(m, a->shape, a->n, b->shape, b->n, 0, 1);
    Vote *out = malloc((a->uses < b->uses ? a->uses : b->uses) * sizeof(Vote));
    i64 count = 0;
    u32 p1 = 0, p2 = 0;
    for (i64 k = 0; k < m->count; k++) {
        Block z = m->found[k];
        while (p1 < a->uses && a->use[p1].at < z.i) p1++;
        while (p2 < b->uses && b->use[p2].at < z.j) p2++;
        while (p1 < a->uses && p2 < b->uses && a->use[p1].at < z.i + z.n && b->use[p2].at < z.j + z.n) {
            i64 at = a->use[p1].at - z.i, bt = b->use[p2].at - z.j;
            if (at < bt) { p1++; continue; }
            if (bt < at) { p2++; continue; }
            Use f = a->use[p1++], g = b->use[p2++];
            if (f.kind != g.kind || !f.target || !g.target) continue;
            if (f.kind == 1) {
                const Chunk *c = chunk_of(v->a, f.target), *d = chunk_of(v->b, g.target);
                if (!c || !d || c->module != d->module) continue;
            }
            out[count++] = (Vote){f.target, g.target, f.kind};
        }
    }
    v->counts[p] = count, v->out[p] = out;
}

/* ---------------------------------------------------------------- 全内核匹配（各步的依据见 match.py 开头） */

#define SHORT 14                                                        /* 不超过这么多条指令算短函数 */
#define SQUEEZE 8                                                       /* 夹住：空隙最多这么多个函数 */
#define WINDOW 250                                                      /* 顺序：空隙最多这么多个函数 */
#define TABLE 700                                                       /* 函数指针表最多看这么多项 */
#define SIMILAR 0.55

static u64 stir(u64 x) { x = (x ^ x >> 32) * 0x9e3779b97f4a7c15ull; return x ^ x >> 29; }

/* 开放寻址：键（非 0）→ 值，没有为 -1 */
typedef struct { u64 *key; i64 *value, cap, count; } Map;

static i64 *map_at(Map *m, u64 key, int make) {
    if (make && 2 * (m->count + 1) > m->cap) {
        Map old = *m;
        m->cap = old.cap ? old.cap * 2 : 1024, m->count = 0;
        m->key = calloc(m->cap, 8), m->value = malloc(m->cap * 8);
        for (i64 i = 0; i < old.cap; i++) if (old.key[i]) *map_at(m, old.key[i], 1) = old.value[i];
        free(old.key), free(old.value);
    }
    if (!m->cap) return NULL;
    u64 at = stir(key) & (m->cap - 1);
    for (; m->key[at]; at = (at + 1) & (m->cap - 1)) if (m->key[at] == key) return &m->value[at];
    if (!make) return NULL;
    m->key[at] = key, m->value[at] = -1, m->count++;
    return &m->value[at];
}

static i64 map_get(Map *m, u64 key) { i64 *at = map_at(m, key, 0); return at ? *at : -1; }
static void map_free(Map *m) { free(m->key), free(m->value); }

typedef struct { u64 base; const u64 *raw; i64 n; i64 *row, *run; } Data;      /* 数据段：逐格是哪个函数（行号），从这一格起连着几个 */
typedef struct { u64 lo, hi; i64 length; } Text;
typedef struct {
    Store *store; Data *data; i64 ndata;
    const i64 *first, *size;                                            /* 每个共有模块的函数：行号从几起、几个 */
    const u8 *open;                                                     /* 逐行：能不能被别的模块引用 */
    const u64 *textva; const Text *text; i64 ntext, known;              /* 字符串地址（升序）；known 行之前是正式的函数 */
    i64 *module, *shape; Map row;                                       /* shape：骨架的编号，一样的骨架同一个号，两边通用 */
} Side;

typedef struct { i64 y, n; } Vote2;
typedef struct { Vote2 *at; i64 n, cap; } Votes2;                       /* 按头一次得票的先后 */
typedef struct { i64 *state, *hit, hits; int round; } Aligned2;         /* 两张表上次对齐时的样子和结果 */
typedef struct { u64 x; int table; Votes2 votes; Aligned2 *tables; i64 tables_cap; } Datum;
typedef struct { i64 why, votes, second, order; double sim; } Reason;
enum { SHAPE = 1, STRINGS, CALLED, ORDER, NEXT, BOTH, SQUEEZED, MUTUAL };

typedef struct {
    Side a, b; i64 modules; int (*ask)(i64, i64), round;                     /* ask(n, 已配上几个)：n 份活能用几个线程；n=0：用完还回去 */
    i64 *pair, *back; Reason *why; i64 order;
    Votes2 *votes; Datum *data; i64 ndata, data_cap; Map datum, banned, sims, cells, shapes; double *sim, *cell; i64 sim_cap, cell_cap;
    i64 *queue, nqueue, queue_cap, *touched, ntouched; u8 *mark;
    i64 *changes, *seen;                                                /* 模块 → 配对改动次数；上次处理时的次数 */
    Matcher *scratch;
} Match;

static void spread(Match *m, Work work, void *ctx, i64 n, i64 grain, void (*drop)(void *)) {
    if (!n) return;
    parallel(work, ctx, n, grain, m->ask((n + grain - 1) / grain, m->order), drop);
    m->ask(0, m->order);
}

static i64 data_row(Side *s, u64 va, i64 *left) {                       /* va 起的函数指针表：返回第一格下标所在的段，*left 是项数 */
    i64 lo = 0, hi = s->ndata;
    while (lo < hi) { i64 mid = (lo + hi) / 2; if (s->data[mid].base <= va) lo = mid + 1; else hi = mid; }
    *left = 0;
    if (!lo || va % 8) return -1;
    Data *d = &s->data[lo - 1];
    i64 at = (va - d->base) / 8;
    if (at >= d->n) return -1;
    *left = d->run[at] < TABLE ? d->run[at] : TABLE;
    return lo - 1;
}

static const i64 *table(Side *s, u64 va, i64 *n) {
    i64 seg = data_row(s, va, n);
    return *n ? s->data[seg].row + (va - s->data[seg].base) / 8 : NULL;
}

static u64 pair_key(const Match *m, i64 a, i64 b) { return ((u64)m->a.shape[a] << 32 | (u64)m->b.shape[b]) + 1; }

static double sim_of(Match *m, i64 a, i64 b) {
    i64 *at = map_at(&m->sims, pair_key(m, a, b), 1);
    if (*at < 0) {
        *at = m->sims.count - 1;
        m->sim = grow(m->sim, &m->sim_cap, *at + 1, 8);
        m->sim[*at] = similarity(m->scratch, &m->a.store->rows[a], &m->b.store->rows[b], 0);
    }
    return m->sim[*at];
}

/* 这些对的相似度先一起算好 */
typedef struct { Match *m; const i64 *x, *y, *at; } Ahead;
static void one_ahead(void *ctx, i64 i, void **scratch) {
    Ahead *s = ctx;
    s->m->sim[s->at[i]] = similarity(scratch_matcher(scratch), &s->m->a.store->rows[s->x[i]], &s->m->b.store->rows[s->y[i]], 0);
}

static void sims_ahead(Match *m, i64 *x, i64 *y, i64 n) {
    i64 *at = malloc((n + 1) * 8), fresh = 0;
    for (i64 i = 0; i < n; i++) {
        i64 *slot = map_at(&m->sims, pair_key(m, x[i], y[i]), 1);
        if (*slot >= 0) continue;
        *slot = m->sims.count - 1;
        x[fresh] = x[i], y[fresh] = y[i], at[fresh++] = *slot;
    }
    m->sim = grow(m->sim, &m->sim_cap, m->sims.count, 8);
    Ahead s = {m, x, y, at};
    spread(m, one_ahead, &s, fresh, 16, matcher_free);
    free(at);
}

static int accept(Match *m, i64 a, i64 b, Reason why, int sure) {
    if (m->pair[a] >= 0 || m->back[b] >= 0 || map_get(&m->banned, ((u64)a << 32 | (u64)b) + 1) >= 0) return 0;
    if (!sure && ((m->a.open[a] && !m->b.open[b]) || constants_differ(m->a.store, a, m->b.store, b, SHORT))) return 0;
    m->pair[a] = b, m->back[b] = a;
    why.order = ++m->order, m->why[a] = why;
    m->queue = grow(m->queue, &m->queue_cap, m->nqueue + 1, 8);
    m->queue[m->nqueue++] = a;
    m->changes[m->a.module[a]]++;
    return 1;
}

static void drop(Match *m, i64 a) {
    i64 b = m->pair[a];
    m->pair[a] = m->back[b] = -1;
    *map_at(&m->banned, ((u64)a << 32 | (u64)b) + 1, 1) = 1;
    m->changes[m->a.module[a]]++;
}

static i64 vote(Votes2 *v, i64 y, i64 n, i64 *index) {
    i64 k = 0;
    while (k < v->n && v->at[k].y != y) k++;
    if (k == v->n) v->at = grow(v->at, &v->cap, k + 1, sizeof(Vote2)), v->at[v->n++] = (Vote2){y, 0};
    if (index) *index = k;
    return v->at[k].n += n;
}

/* 票数最高的 most 项，同票按先后。返回项数。 */
static i64 top(const Votes2 *v, i64 most, Vote2 *out) {
    i64 n = 0;
    for (i64 k = 0; k < v->n; k++) {
        i64 at = n < most ? n++ : most;
        if (at == most) { if (v->at[k].n <= out[most - 1].n) continue; at = most - 1; }
        while (at && out[at - 1].n < v->at[k].n) out[at] = out[at - 1], at--;
        out[at] = v->at[k];
    }
    return n;
}

static void touch(Match *m, i64 x) { if (!m->mark[x]) m->mark[x] = 1, m->touched[m->ntouched++] = x; }

/* 两个数据地址都是函数指针表时按序对齐：已配对的项当锚点，等长空隙逐项投票。 */
static void vote_table(Match *m, Datum *d, i64 index) {
    if (!d->table) return;
    i64 la, lb;
    const i64 *a = table(&m->a, d->x, &la), *b = table(&m->b, d->votes.at[index].y, &lb);
    if (lb < 4) return;
    if (index >= d->tables_cap) {
        i64 had = d->tables_cap;
        d->tables = grow(d->tables, &d->tables_cap, index + 1, sizeof(Aligned2));
        memset(d->tables + had, 0, (d->tables_cap - had) * sizeof(Aligned2));
    }
    Aligned2 *t = &d->tables[index];
    if (t->round == m->round) return;
    t->round = m->round;
    int same = t->state != NULL;
    if (!same) t->state = malloc(la * 8), t->hit = malloc(la * 16);
    for (i64 i = 0; i < la; i++) if (!same || t->state[i] != m->pair[a[i]]) t->state[i] = m->pair[a[i]], same = 0;
    if (!same) {                                                        /* 表里各项的配对没变过，对齐结果就不变 */
        u32 known[TABLE], other[TABLE];
        for (i64 i = 0; i < la; i++) known[i] = (u32)t->state[i];
        for (i64 j = 0; j < lb; j++) other[j] = (u32)b[j];
        run_blocks(m->scratch, known, la, other, lb, 0, 1);
        i64 count = m->scratch->count, i = 0, j = 0;
        Block *found = memcpy(malloc((count + 1) * sizeof(Block)), m->scratch->found ? m->scratch->found : (Block *)known, count * sizeof(Block));
        found[count] = (Block){la, lb, 0};
        t->hits = 0;
        for (i64 k = 0; k <= count; i = found[k].i + found[k].n, j = found[k].j + found[k].n, k++)
            if (found[k].i - i == found[k].j - j)
                for (; i < found[k].i; i++, j++) {
                    i64 p = a[i], q = b[j];
                    if (m->pair[p] < 0 && m->a.module[p] == m->b.module[q] && sim_of(m, p, q) >= SIMILAR) t->hit[2 * t->hits] = p, t->hit[2 * t->hits++ + 1] = q;
                }
        free(found);
    }
    for (i64 k = 0; k < t->hits; k++) vote(&m->votes[t->hit[2 * k]], t->hit[2 * k + 1], 2, NULL), touch(m, t->hit[2 * k]);
}

static Datum *datum(Match *m, u64 x) {
    i64 *at = map_at(&m->datum, x, 1);
    if (*at < 0) {
        *at = m->ndata;
        m->data = grow(m->data, &m->data_cap, m->ndata + 1, sizeof(Datum));
        i64 n;
        table(&m->a, x, &n);
        m->data[m->ndata++] = (Datum){.x = x, .table = n >= 4};
    }
    return &m->data[*at];
}

/* 一边倒的数据对应：第一名的票数，没有为 0 */
static i64 agreed(const Datum *d, i64 *y, i64 *second) {
    Vote2 best[2] = {{0, 0}, {0, 0}};
    top(&d->votes, 2, best);
    *y = best[0].y, *second = best[1].n;
    return best[0].n >= 3 * best[1].n ? best[0].n : 0;
}

/* x 几乎一致地指向 y，而 y 已被只有零星证据的别人占住：撤掉占位的。 */
static void evict(Match *m, i64 x) {
    Vote2 best[2] = {{0, 0}, {0, 0}};
    top(&m->votes[x], 2, best);
    i64 y = best[0].y, n = best[0].n, holder = m->back[y], theirs = 0;
    if (holder < 0 || n < 20 || n < 5 * best[1].n) return;
    for (i64 k = 0; k < m->votes[holder].n; k++) if (m->votes[holder].at[k].y == y) theirs = m->votes[holder].at[k].n;
    if (n < 5 * theirs || sim_of(m, holder, y) >= 0.9) return;
    drop(m, holder);
}

static void decide(Match *m, i64 x) {
    if (m->pair[x] >= 0 || !m->votes[x].n) return;
    evict(m, x);
    Vote2 best[6];
    i64 n = top(&m->votes[x], 6, best), y = -1, votes = 0, second = 0;
    for (i64 k = 0; k < n; k++) {
        if (m->back[best[k].y] >= 0 || (m->a.open[x] && !m->b.open[best[k].y])) continue;
        if (y < 0) y = best[k].y, votes = best[k].n;
        else { second = best[k].n; break; }
    }
    if (y < 0 || votes < 2 * second) return;
    double sim = sim_of(m, x, y);
    if ((sim >= SIMILAR || (votes >= 6 && votes >= 5 * second)) && (votes >= 2 || sim >= 0.7))
        accept(m, x, y, (Reason){.why = CALLED, .votes = votes, .second = second, .sim = sim}, 0);
}

static int by_address(const void *x, const void *y) { u64 a = ((u64 *)x)[0], b = ((u64 *)y)[0]; return (a > b) - (a < b); }

/* 得过票的按地址从低到高裁决 */
static void decide_all(Match *m) {
    i64 n = m->ntouched, some = 0;
    u64 *order = malloc((n + 1) * 16);
    i64 *x = malloc((n + 1) * 8), *y = malloc((n + 1) * 8);
    for (i64 k = 0; k < n; k++) order[2 * k] = m->a.store->rows[m->touched[k]].va, order[2 * k + 1] = m->touched[k], m->mark[m->touched[k]] = 0;
    m->ntouched = 0;
    qsort(order, n, 16, by_address);
    for (i64 k = 0; k < n; k++) {
        i64 at = order[2 * k + 1];
        Vote2 best[6];
        if (m->pair[at] >= 0) continue;
        for (i64 i = 0, many = top(&m->votes[at], 6, best); i < many; i++)
            if (m->back[best[i].y] < 0 && (!m->a.open[at] || m->b.open[best[i].y])) { x[some] = at, y[some++] = best[i].y; break; }
    }
    sims_ahead(m, x, y, some);
    for (i64 k = 0; k < n; k++) decide(m, order[2 * k + 1]);
    free(order), free(x), free(y);
}

static void propagate(Match *m) {
    while (m->nqueue) {
        i64 n = 0;
        i64 *x = malloc(m->nqueue * 8), *y = malloc(m->nqueue * 8), *counts = malloc(m->nqueue * 8);
        for (i64 k = 0; k < m->nqueue; k++)                              /* 排队期间可能被撤掉 */
            if (m->pair[m->queue[k]] >= 0) x[n] = m->queue[k], y[n++] = m->pair[m->queue[k]];
        m->nqueue = 0;
        Votes v = {m->a.store, m->b.store, x, y, malloc((n + 1) * sizeof(Vote *)), counts};
        spread(m, one_vote, &v, n, 16, matcher_free);
        for (i64 p = 0; p < n; p++) {
            for (i64 k = 0; k < counts[p]; k++) {
                Vote f = v.out[p][k];
                if (f.kind == 1) {
                    i64 at = map_get(&m->a.row, f.x);
                    vote(&m->votes[at], map_get(&m->b.row, f.y), 1, NULL), touch(m, at);
                } else {
                    Datum *d = datum(m, f.x);
                    i64 index;
                    if (vote(&d->votes, f.y, 1, &index) == 1) vote_table(m, d, index);
                }
            }
            free(v.out[p]);
        }
        free(v.out), free(x), free(y), free(counts);
        decide_all(m);
    }
}

/* ---- 顺序、相邻、夹住、互为最佳 */

/* 这个模块的配对从上次跑这一步之前到现在没动过：再跑一遍结果相同，跳过。 */
static int idle(Match *m, int step, i64 module) {
    i64 now = m->changes[module], *seen = &m->seen[4 * module + step];
    int same = *seen == now;
    *seen = now;
    return same;
}

typedef struct { i64 *x, *y, *xo, *yo, n, nx, ny, cx, cy, cxo, cyo; } Gaplist;

/* 相邻两个锚点之间，两边还没配对的函数。 */
static Gaplist gaps_of(Match *m, int step, i64 most) {
    Gaplist g = {0};
    g.xo = grow(NULL, &g.cxo, 1, 8), g.yo = grow(NULL, &g.cyo, 1, 8);
    g.xo[0] = g.yo[0] = 0;
    for (i64 k = 0; k < m->modules; k++) {
        i64 fa = m->a.first[k], na = m->a.size[k], fb = m->b.first[k], nb = m->b.size[k], len = 0;
        if (idle(m, step, m->a.module[fa])) continue;
        i64 *tail = malloc((na + 1) * 8), *from = malloc((na + 1) * 8), *chain = malloc((na + 2) * 8);      /* 最长严格递增子序列 */
        for (i64 i = 0; i < na; i++) {
            i64 j = m->pair[fa + i] - fb, lo = 0, hi = len;
            if (m->pair[fa + i] < 0 || j < 0 || j >= nb) continue;
            while (lo < hi) { i64 mid = (lo + hi) / 2; if (m->pair[fa + tail[mid]] - fb < j) lo = mid + 1; else hi = mid; }
            from[i] = lo ? tail[lo - 1] : -1;
            tail[lo] = i;
            if (lo == len) len++;
        }
        for (i64 at = len ? tail[len - 1] : -1, c = len; at >= 0; at = from[at]) chain[--c] = at;
        chain[len] = na;
        for (i64 c = 0, i0 = -1, j0 = -1; c <= len; c++) {
            i64 i1 = chain[c], j1 = c < len ? m->pair[fa + i1] - fb : nb, nx = g.nx, ny = g.ny;
            if (i1 - i0 > 1 && j1 - j0 > 1) {
                g.x = grow(g.x, &g.cx, g.nx + i1 - i0, 8), g.y = grow(g.y, &g.cy, g.ny + j1 - j0, 8);
                for (i64 i = i0 + 1; i < i1; i++) if (m->pair[fa + i] < 0) g.x[g.nx++] = fa + i;
                for (i64 j = j0 + 1; j < j1; j++) if (m->back[fb + j] < 0) g.y[g.ny++] = fb + j;
                if (g.nx == nx || g.ny == ny || g.nx - nx > most || g.ny - ny > most) g.nx = nx, g.ny = ny;
                else {
                    g.xo = grow(g.xo, &g.cxo, ++g.n + 1, 8), g.yo = grow(g.yo, &g.cyo, g.n + 1, 8);
                    g.xo[g.n] = g.nx, g.yo[g.n] = g.ny;
                }
            }
            i0 = i1, j0 = j1;
        }
        free(tail), free(from), free(chain);
    }
    return g;
}

static void gaps_free(Gaplist *g) { free(g->x), free(g->y), free(g->xo), free(g->yo); }

/* 一批空隙两两的相似度（到 SIMILAR 为止）：同样的一对骨架只算一次，几轮之间也记着。 */
typedef struct { Match *m; const Gaplist *g; const i64 *x, *y, *at; i64 *at_of; const i64 *start; Aligned *out; i64 *counts; } Fill;

static void one_fresh(void *ctx, i64 i, void **scratch) {
    Fill *f = ctx;
    f->m->cell[f->at[i]] = similarity(scratch_matcher(scratch), &f->m->a.store->rows[f->x[i]], &f->m->b.store->rows[f->y[i]], SIMILAR);
}

static void one_gap(void *ctx, i64 k, void **scratch) {
    Fill *f = ctx;
    i64 n = f->g->xo[k + 1] - f->g->xo[k], m = f->g->yo[k + 1] - f->g->yo[k];
    double *sims = malloc(n * m * 8);
    for (i64 i = 0; i < n * m; i++) sims[i] = f->m->cell[f->at_of[f->start[k] + i]];
    f->counts[k] = align(n, m, sims, SIMILAR, f->out + f->g->xo[k]);
    free(sims);
}

static i64 fill(Match *m) {
    Gaplist g = gaps_of(m, 0, WINDOW);
    i64 *start = malloc((g.n + 1) * 8), cells = 0, fresh = 0, cx = 0, cy = 0, ca = 0, added = 0, *x = NULL, *y = NULL, *at = NULL;
    for (i64 k = 0; k < g.n; k++) start[k] = cells, cells += (g.xo[k + 1] - g.xo[k]) * (g.yo[k + 1] - g.yo[k]);
    i64 *at_of = malloc((cells + 1) * 8), *seen = malloc((m->b.store->count + 1) * 8), *stamp = malloc((m->shapes.count + 1) * 8), stamps = 0;
    memset(stamp, 0xff, (m->shapes.count + 1) * 8);
    for (i64 k = 0; k < g.n; k++) {
        i64 n = g.xo[k + 1] - g.xo[k], w = g.yo[k + 1] - g.yo[k], *rows = g.x + g.xo[k], *columns = g.y + g.yo[k], *out = at_of + start[k];
        stamps++;
        for (i64 j = 0; j < w; j++) {                                    /* 这一列和前面哪一列骨架相同 */
            i64 shape = m->b.shape[columns[j]];
            seen[j] = stamp[shape] >> 32 == stamps ? stamp[shape] & 0xffffffff : j;
            if (seen[j] == j) stamp[shape] = stamps << 32 | j;
        }
        for (i64 i = 0; i < n; i++)
            for (i64 j = 0; j < w; j++) {
                if (seen[j] != j) { out[i * w + j] = out[i * w + seen[j]]; continue; }
                i64 *slot = map_at(&m->cells, pair_key(m, rows[i], columns[j]), 1);
                if (*slot < 0) {
                    *slot = m->cells.count - 1;
                    x = grow(x, &cx, fresh + 1, 8), y = grow(y, &cy, fresh + 1, 8), at = grow(at, &ca, fresh + 1, 8);
                    x[fresh] = rows[i], y[fresh] = columns[j], at[fresh++] = *slot;
                }
                out[i * w + j] = *slot;
            }
    }
    m->cell = grow(m->cell, &m->cell_cap, m->cells.count + 1, 8);
    Fill f = {m, &g, x, y, at, at_of, start, malloc((g.nx + 1) * sizeof(Aligned)), malloc((g.n + 1) * 8)};
    spread(m, one_fresh, &f, fresh, 16, matcher_free);
    spread(m, one_gap, &f, g.n, 8, NULL);
    for (i64 k = 0; k < g.n; k++) {
        int whole = f.counts[k] == g.xo[k + 1] - g.xo[k] && f.counts[k] == g.yo[k + 1] - g.yo[k];
        for (i64 i = 0; i < f.counts[k]; i++) {
            Aligned one = f.out[g.xo[k] + i];
            if (one.sim >= 0.75 && (one.margin >= 0.1 || whole))
                added += accept(m, g.x[g.xo[k] + one.i], g.y[g.yo[k] + one.j], (Reason){.why = ORDER, .sim = one.sim}, 0);
        }
    }
    gaps_free(&g), free(f.out), free(f.counts), free(start), free(at_of), free(seen), free(stamp), free(x), free(y), free(at);
    return added;
}

static i64 grow_next(Match *m) {
    i64 added = 0;
    for (i64 k = 0; k < m->modules; k++) {
        i64 fa = m->a.first[k], na = m->a.size[k], fb = m->b.first[k], nb = m->b.size[k];
        if (idle(m, 1, m->a.module[fa])) continue;
        for (int step = 1; step >= -1; step -= 2)
            for (i64 i = step == 1 ? 0 : na - 1; i >= 0 && i < na; i += step) {
                i64 p = i - step, a = fa + i;
                if (m->pair[a] >= 0 || p < 0 || p >= na || m->pair[fa + p] < fb || m->pair[fa + p] >= fb + nb) continue;
                i64 j = m->pair[fa + p] - fb + step;
                if (j < 0 || j >= nb || m->back[fb + j] >= 0) continue;
                i64 n = i + step, o = j + step;
                int both = n >= 0 && n < na && o >= 0 && o < nb && m->pair[fa + n] == fb + o;
                double sim = sim_of(m, a, fb + j);
                if ((both && sim >= 0.5) || (sim >= 0.8 && m->a.store->rows[a].n >= 6))
                    added += accept(m, a, fb + j, (Reason){.why = both ? BOTH : NEXT, .sim = sim}, 0);
            }
    }
    return added;
}

static i64 squeeze(Match *m) {
    Gaplist g = gaps_of(m, 2, INT64_MAX);
    i64 added = 0;
    for (i64 k = 0; k < g.n; k++) {
        i64 n = g.xo[k + 1] - g.xo[k], *x = g.x + g.xo[k], *y = g.y + g.yo[k];
        if (n != g.yo[k + 1] - g.yo[k] || n > SQUEEZE) continue;
        double least = 1;
        for (i64 i = 0; i < n; i++) { double sim = sim_of(m, x[i], y[i]); if (sim < least) least = sim; }
        if (least >= (n <= 2 ? 0.3 : 0.5))
            for (i64 i = 0; i < n; i++) added += accept(m, x[i], y[i], (Reason){.why = SQUEEZED, .sim = sim_of(m, x[i], y[i])}, 1);
    }
    gaps_free(&g);
    return added;
}

typedef struct { i64 row, size; } Free;
static int by_size(const void *x, const void *y) { const Free *a = x, *b = y; return a->size != b->size ? (a->size > b->size) - (a->size < b->size) : (a->row > b->row) - (a->row < b->row); }

static i64 unpaired(const Side *s, i64 k, const i64 *taken, Free *out) {      /* 模块里还没配对、不太短的函数，按大小排 */
    i64 n = 0;
    for (i64 r = s->first[k]; r < s->first[k] + s->size[k]; r++) if (taken[r] < 0 && s->store->rows[r].n >= 20) out[n++] = (Free){r, s->store->rows[r].n};
    qsort(out, n, sizeof(Free), by_size);
    return n;
}

typedef struct { i64 x, y; double sim; } Near;
typedef struct { Match *m; const Free *a, *b; const i64 *lo, *hi; double floor, margin; Near **near; i64 *count; _Atomic double *best_a, *best_b; } Mutual;

static int by_near(const void *x, const void *y) { const Near *a = x, *b = y; return a->sim != b->sim ? (a->sim < b->sim) - (a->sim > b->sim) : (a->y > b->y) - (a->y < b->y); }
static int by_column(const void *x, const void *y) { const Near *a = x, *b = y; return (a->y > b->y) - (a->y < b->y); }
static void raise_to(_Atomic double *best, double sim) { for (double old = *best; old < sim && !atomic_compare_exchange_weak(best, &old, sim);); }

/* 从上界最高的比起。比双方各自已有的最佳都低出 margin 还多的，不影响任何一边的结论，不用算准。 */
static void one_mutual(void *ctx, i64 i, void **scratch) {
    Mutual *u = ctx;
    i64 n = 0, cap = 0, kept = 0;
    Near *out = NULL;
    const Row *a = &u->m->a.store->rows[u->a[i].row];
    for (i64 j = u->lo[i]; j < u->hi[i]; j++) {
        double most = roughly(a, &u->m->b.store->rows[u->b[j].row]);
        if (most >= u->floor) out = grow(out, &cap, n + 1, sizeof(Near)), out[n++] = (Near){i, j, most};
    }
    if (n) qsort(out, n, sizeof(Near), by_near);
    for (i64 k = 0; k < n; k++) {
        double ta = u->best_a[i], tb = u->best_b[out[k].y], least = (ta < tb ? ta : tb) - u->margin - 1e-9;
        if (least < u->floor) least = u->floor;
        if (out[k].sim < least) continue;
        double sim = similarity(scratch_matcher(scratch), a, &u->m->b.store->rows[u->b[out[k].y].row], least);
        if (sim < least) continue;
        raise_to(&u->best_a[i], sim), raise_to(&u->best_b[out[k].y], sim);
        out[kept++] = (Near){i, out[k].y, sim};
    }
    if (kept) qsort(out, kept, sizeof(Near), by_column);
    u->near[i] = out, u->count[i] = kept;
}

static void best_two(double *best, double sim) { if (sim > best[0]) best[1] = best[0], best[0] = sim; else if (sim > best[1]) best[1] = sim; }

static i64 mutual(Match *m) {                                          /* 各模块互不影响，一起算 */
    const double floor = 0.7, margin = 0.1;
    i64 na = 0, nb = 0, added = 0;
    for (i64 k = 0; k < m->modules; k++) na += m->a.size[k], nb += m->b.size[k];
    Free *a = malloc((na + 1) * sizeof(Free)), *b = malloc((nb + 1) * sizeof(Free));
    i64 *lo = malloc((na + 1) * 8), *hi = malloc((na + 1) * 8);
    na = nb = 0;
    for (i64 k = 0; k < m->modules; k++) {
        if (idle(m, 3, m->a.module[m->a.first[k]])) continue;
        i64 ma = unpaired(&m->a, k, m->pair, a + na), mb = unpaired(&m->b, k, m->back, b + nb);
        for (i64 i = 0, l = 0, h = 0; i < ma; i++) {
            double size = a[na + i].size;
            while (l < mb && b[nb + l].size < size * 0.7) l++;
            while (h < mb && b[nb + h].size <= size / 0.7) h++;
            lo[na + i] = nb + l, hi[na + i] = nb + h;
        }
        na += ma, nb += mb;
    }
    Mutual u = {m, a, b, lo, hi, floor - margin, margin, malloc((na + 1) * sizeof(Near *)), malloc((na + 1) * 8), calloc(na + 1, 8), calloc(nb + 1, 8)};
    spread(m, one_mutual, &u, na, 4, matcher_free);
    double (*best_a)[2] = calloc(na + 1, 16), (*best_b)[2] = calloc(nb + 1, 16);
    for (i64 i = 0; i < na; i++) for (i64 k = 0; k < u.count[i]; k++) best_two(best_a[i], u.near[i][k].sim), best_two(best_b[u.near[i][k].y], u.near[i][k].sim);
    for (i64 i = 0; i < na; i++) {
        for (i64 k = 0; k < u.count[i]; k++) {
            Near f = u.near[i][k];
            double ra = f.sim == best_a[i][0] ? best_a[i][1] : 1, rb = f.sim == best_b[f.y][0] ? best_b[f.y][1] : 1;
            if (f.sim >= floor && f.sim - (ra > rb ? ra : rb) >= margin) added += accept(m, a[i].row, b[f.y].row, (Reason){.why = MUTUAL, .sim = f.sim}, 1);
        }
        free(u.near[i]);
    }
    free(a), free(b), free(lo), free(hi), free(u.near), free(u.count), free((void *)u.best_a), free((void *)u.best_b), free(best_a), free(best_b);
    return added;
}

/* 位置证据配的对里，数据引用和别处的定论矛盾的撤掉。返回撤掉的个数。 */
static i64 refute(Match *m) {
    i64 count = 0, *wrong = malloc((m->a.store->count + 1) * 8);
    for (i64 a = 0; a < m->a.store->count; a++) {
        if (m->pair[a] < 0 || (m->why[a].why != ORDER && m->why[a].why != NEXT && m->why[a].why != BOTH && m->why[a].why != CALLED)) continue;
        const Row *x = &m->a.store->rows[a], *y = &m->b.store->rows[m->pair[a]];
        if (x->n > SHORT || x->n != y->n) continue;
        for (u32 i = 0; i < x->uses; i++) {
            if (x->use[i].kind != 2) continue;
            u64 to = 0;
            for (u32 j = 0; j < y->uses; j++) if (y->use[j].kind == 2 && y->use[j].at == x->use[i].at) to = y->use[j].target;
            i64 known = to ? map_get(&m->datum, x->use[i].target) : -1, sure, second;
            if (known >= 0 && agreed(&m->data[known], &sure, &second) >= 2 && (u64)sure != to) { wrong[count++] = a; break; }
        }
    }
    for (i64 k = 0; k < count; k++) drop(m, wrong[k]);
    free(wrong);
    return count;
}

/* ---- 锚点 */

typedef struct { u64 lo, hi; } Key;                                     /* 内容的 128 位指纹，全 0 = 不参加 */

static Key shape_key(const Row *r) {
    Key k = {0, 0};
    if (r->n < 8) return k;
    for (u32 i = 0; i < r->n; i++) k.lo = stir(k.lo ^ r->shape[i]) + i, k.hi = (k.hi ^ r->shape[i]) * 0x100000001b3ull + (k.hi >> 47);
    k.lo |= 1;
    return k;
}

static const Text *text_at(const Side *s, u64 va) {
    i64 lo = 0, hi = s->ntext;
    while (lo < hi) { i64 mid = (lo + hi) / 2; if (s->textva[mid] < va) lo = mid + 1; else hi = mid; }
    return lo < s->ntext && s->textva[lo] == va && s->text[lo].length >= 0 ? &s->text[lo] : NULL;
}

/* 引用的字符串集合。冷块（新编译器拆出来的不返回的路径）的算在调用者头上，自己不参加。 */
static Key string_key(const Side *s, i64 row) {
    const Text *seen[512];
    i64 n = 0, length = 0;
    Key k = {0, 0};
    const Row *r = &s->store->rows[row];
    if (r->cold) return k;
    for (int inner = 0; inner < 2; inner++)
        for (u32 i = 0; i < r->uses; i++) {
            const Row *from = r;
            u32 lo = i, hi = i + 1;
            if (inner) {
                i64 callee = r->use[i].kind == 1 ? map_get((Map *)&s->row, r->use[i].target) : -1;
                if (callee < 0 || callee >= s->known || !s->store->rows[callee].cold) continue;
                from = &s->store->rows[callee], lo = 0, hi = from->uses;
            } else if (r->use[i].kind != 2) continue;
            for (u32 j = lo; j < hi; j++) {
                const Text *t = from->use[j].kind == 2 ? text_at(s, from->use[j].target) : NULL;
                if (!t) continue;
                i64 at = 0;
                while (at < n && (seen[at]->lo != t->lo || seen[at]->hi != t->hi)) at++;
                if (at < n || n == 512) continue;
                seen[n++] = t;
                k.lo += stir(t->lo), k.hi += stir(t->hi ^ 0x5bd1e995), length += t->length;
            }
        }
    if (length < 12) return (Key){0, 0};
    k.lo |= 1;
    return k;
}

typedef struct { Side *s; Key *shape, *string; } Keys;
static void one_key(void *ctx, i64 i, void **scratch) { Keys *k = ctx; k->shape[i] = shape_key(&k->s->store->rows[i]), k->string[i] = string_key(k->s, i); }

typedef struct { Key key; i64 count[2], row[2]; } Shared;

static void anchor(Match *m) {
    Key *key[2][2];
    for (int side = 0; side < 2; side++) {
        Side *s = side ? &m->b : &m->a;
        for (int k = 0; k < 2; k++) key[k][side] = malloc((s->known + 1) * sizeof(Key));
        Keys k = {s, key[0][side], key[1][side]};
        spread(m, one_key, &k, s->known, 256, NULL);
    }
    for (i64 k = 0; k < m->modules; k++)
        for (int what = 0; what < 2; what++) {                           /* 先骨架，后字符串 */
            i64 total = m->a.size[k] + m->b.size[k], cap = 16;
            while (cap < 2 * total) cap *= 2;
            Shared *slot = calloc(cap, sizeof(Shared));
            Shared **mine = calloc(m->a.size[k] + 1, sizeof *mine);
            for (int side = 0; side < 2; side++) {
                Side *s = side ? &m->b : &m->a;
                for (i64 i = 0; i < s->size[k]; i++) {
                    Key x = key[what][side][s->first[k] + i];
                    if (!x.lo) continue;
                    u64 at = stir(x.lo) & (cap - 1);
                    while (slot[at].key.lo && (slot[at].key.lo != x.lo || slot[at].key.hi != x.hi)) at = (at + 1) & (cap - 1);
                    slot[at].key = x, slot[at].count[side]++, slot[at].row[side] = s->first[k] + i;
                    if (!side) mine[i] = &slot[at];
                }
            }
            for (i64 i = 0; i < m->a.size[k]; i++) {
                Shared *f = mine[i];
                if (!f || f->count[0] != 1 || f->count[1] != 1) continue;
                if (!what || sim_of(m, f->row[0], f->row[1]) >= 0.4) accept(m, f->row[0], f->row[1], (Reason){.why = what ? STRINGS : SHAPE}, 0);
            }
            free(slot), free(mine);
        }
    for (int k = 0; k < 4; k++) free(key[k / 2][k % 2]);
}

/* ---- 入口 */

/* n 个地址处的字符串（\t \n 和可见 ASCII，4 个以上，最多看 400 字节）：length 为 -1 表示不是；要先按正则抹掉版本号的给 -2，由调用者算。 */
static Text text_of(const u8 *s, i64 n) {
    Text t = {0x243f6a8885a308d3ull, 0x13198a2e03707344ull, n};
    for (i64 i = 0; i < n; i++) t.lo = (t.lo ^ s[i]) * 0x100000001b3ull, t.hi = stir(t.hi + s[i]);
    return t;
}

void text_key(const u8 *s, i64 n, Text *out) { *out = text_of(s, n); }

void texts(const u64 *base, const u8 *const *raw, const i64 *size, i64 segs, const u64 *va, i64 n, Text *out) {
    for (i64 k = 0, seg = 0; k < n; k++) {                              /* va 升序 */
        while (seg < segs && base[seg] <= va[k]) seg++;
        out[k].length = -1;
        if (!seg || va[k] >= base[seg - 1] + size[seg - 1]) continue;
        const u8 *s = raw[seg - 1] + (va[k] - base[seg - 1]);
        i64 most = size[seg - 1] - (va[k] - base[seg - 1]), len = 0;
        int odd = 0;
        if (most > 400) most = 400;
        for (; len < most && s[len]; len++) {
            u8 c = s[len], next = len + 1 < most ? s[len + 1] : 0;
            if (c != '\t' && c != '\n' && (c < 0x20 || c > 0x7e)) { len = 0; break; }
            odd |= ((c == '-' || c == ':') && next >= '0' && next <= '9') || (c == '@' && next == '/') || (c == '/' && next == 'B');
        }
        if (len < 4) continue;
        if (odd) out[k] = (Text){va[k] - base[seg - 1], len, -2};
        else out[k] = text_of(s, len);
    }
}

static void side_make(Side *s, Map *shapes, const Row ***first) {
    static _Thread_local i64 cap;
    if (!shapes->count) cap = 0;
    s->shape = malloc((s->store->count + 1) * 8);
    for (i64 i = 0; i < s->store->count; i++) {
        const Row *r = &s->store->rows[i];
        u64 key = r->n;
        for (u32 k = 0; k < r->n; k++) key = (key ^ r->shape[k]) * 0x9e3779b97f4a7c15ull, key ^= key >> 29;
        for (i64 *at;; key++) {                                          /* 指纹碰上了就往后挪一个 */
            at = map_at(shapes, key | 1ull << 63, 1);
            if (*at < 0) {
                *at = shapes->count - 1;
                *first = grow(*first, &cap, shapes->count, sizeof(Row *));
                (*first)[*at] = r;
            }
            s->shape[i] = *at;
            if ((*first)[*at]->n == r->n && (!r->n || !memcmp((*first)[*at]->shape, r->shape, r->n * 4))) break;
        }
    }
    for (i64 i = 0; i < s->store->count; i++) {
        *map_at(&s->row, s->store->rows[i].va, 1) = i;
    }
    s->module = malloc((s->store->count + 1) * 8);
    for (i64 i = 0; i < s->store->count; i++) s->module[i] = chunk_of(s->store, s->store->rows[i].va)->module;
    for (i64 k = 0; k < s->ndata; k++) {
        Data *d = &s->data[k];
        d->row = malloc((d->n + 1) * 8), d->run = malloc((d->n + 1) * 8);
        d->run[d->n] = 0;
        for (i64 i = d->n - 1; i >= 0; i--) {
            u64 va = (d->raw[i] & 0xfffffffffull) | 0xfffffff000000000ull;
            d->row[i] = d->raw[i] && chunk_of(s->store, va) ? map_get(&s->row, va) : -1;
            d->run[i] = d->row[i] >= 0 ? d->run[i + 1] + 1 : 0;
        }
    }
}

/* base/raw/cells：数据段；first/size：每个共有模块的函数行号。两边各一份。 */
typedef struct { Store *store; const u64 *base; const u64 *const *raw; const i64 *cells; i64 segs; const i64 *first, *size; const u8 *open;
                 const u64 *textva; const Text *text; i64 ntext, known; } Given;

Match *match_run(const Given *given, i64 modules, i64 names, int (*ask)(i64, i64)) {
    Match *m = calloc(1, sizeof *m);
    const Row **shapes = NULL;
    for (int k = 0; k < 2; k++) {
        const Given *g = &given[k];
        Side *s = k ? &m->b : &m->a;
        *s = (Side){.store = g->store, .data = calloc(g->segs + 1, sizeof(Data)), .ndata = g->segs, .first = g->first, .size = g->size, .open = g->open,
                    .textva = g->textva, .text = g->text, .ntext = g->ntext, .known = g->known};
        for (i64 i = 0; i < g->segs; i++) s->data[i] = (Data){g->base[i], g->raw[i], g->cells[i]};
        side_make(s, &m->shapes, &shapes);
    }
    free(shapes);
    i64 na = m->a.store->count, nb = m->b.store->count;
    m->modules = modules, m->ask = ask, m->round = 1, m->scratch = calloc(1, sizeof(Matcher));
    m->pair = memset(malloc((na + 1) * 8), 0xff, na * 8), m->back = memset(malloc((nb + 1) * 8), 0xff, nb * 8);
    m->why = calloc(na + 1, sizeof(Reason)), m->votes = calloc(na + 1, sizeof(Votes2)), m->touched = malloc((na + 1) * 8), m->mark = calloc(na + 1, 1);
    m->changes = calloc(names + 1, 8), m->seen = memset(malloc((names + 1) * 32), 0xff, (names + 1) * 32);
    anchor(m);
    for (int last = 1;;) {
        propagate(m);
        m->round++;                                                     /* 锚点变多了，表重对一遍 */
        for (i64 k = 0, count = m->ndata; k < count; k++) {
            i64 y, second, index = 0;
            Datum *d = &m->data[k];
            if (!d->table || !agreed(d, &y, &second)) continue;
            while (d->votes.at[index].y != y) index++;
            vote_table(m, d, index);
        }
        decide_all(m);
        propagate(m);
        i64 added = fill(m);
        if (added + grow_next(m)) continue;
        if (refute(m)) {
            added = fill(m);
            if (added + grow_next(m)) continue;
        }
        if (squeeze(m)) continue;
        if (!last || !mutual(m)) break;
        last = 0;                                                       /* 最慢的一步，只跑一次 */
    }
    return m;
}

typedef struct { u64 a, b; Reason why; } Paired;
typedef struct { u64 x, y; i64 n, second; } Agreed;
static int by_order(const void *x, const void *y) { i64 a = ((Paired *)x)->why.order, b = ((Paired *)y)->why.order; return (a > b) - (a < b); }

/* 配上的函数，按配上的先后。返回个数，out 至少旧函数总数那么大。 */
i64 match_pairs(const Match *m, Paired *out) {
    i64 n = 0;
    for (i64 a = 0; a < m->a.store->count; a++) if (m->pair[a] >= 0) out[n++] = (Paired){m->a.store->rows[a].va, m->b.store->rows[m->pair[a]].va, m->why[a]};
    qsort(out, n, sizeof(Paired), by_order);
    return n;
}

i64 match_data(const Match *m, Agreed *out) {
    i64 n = 0;
    for (i64 k = 0; k < m->ndata; k++) {
        i64 y, second, votes = agreed(&m->data[k], &y, &second);
        if (!votes) continue;
        if (out) out[n] = (Agreed){m->data[k].x, y, votes, second};
        n++;
    }
    return n;
}

void match_free(Match *m) {
    for (int k = 0; k < 2; k++) {
        Side *s = k ? &m->b : &m->a;
        for (i64 i = 0; i < s->ndata; i++) free(s->data[i].row), free(s->data[i].run);
        free(s->data), free(s->module), free(s->shape), map_free(&s->row);
    }
    for (i64 i = 0; i < m->a.store->count; i++) free(m->votes[i].at);
    for (i64 i = 0; i < m->ndata; i++) {
        for (i64 k = 0; k < m->data[i].tables_cap; k++) free(m->data[i].tables[k].state), free(m->data[i].tables[k].hit);
        free(m->data[i].tables), free(m->data[i].votes.at);
    }
    map_free(&m->datum), map_free(&m->banned), map_free(&m->sims), map_free(&m->cells), map_free(&m->shapes), matcher_free(m->scratch);
    free(m->pair), free(m->back), free(m->why), free(m->votes), free(m->data), free(m->sim), free(m->cell), free(m->queue), free(m->touched), free(m->mark), free(m->changes), free(m->seen), free(m);
}

