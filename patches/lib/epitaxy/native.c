/* Epitaxy 与 classes 最热的内层循环。语义与 Python 版逐条一致：
 *   blocks    = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
 *   score     = match.similarity（多重集上界 < 0.4 直接返回上界，否则 ratio）
 *   align     = match.Matcher._align 的保序对齐
 *   sweep     = 按控制流切函数
 * 函数特征放在 Store 里（每个函数一行），批量接口用多线程。由 native.py 编译和调用。 */
#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t i64;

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
    i64 *head, *next; i64 head_cap, next_cap;               /* 稀疏路径：按值串起 b 的下标 */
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

/* 稀疏：长序列用。a、b 是紧凑编号，head/next 是 b 里每个值的下标链（升序）。 */
static Block longest_sparse(Matcher *m, const u32 *a, Range r) {
    Block out = {r.alo, r.blo, 0};
    i64 *old = m->len[0], *now = m->len[1], *oldt = m->touched[0], *nowt = m->touched[1], oldn = 0;
    for (i64 i = r.alo; i < r.ahi; i++) {
        i64 nown = 0;
        for (i64 j = m->head[a[i]]; j >= 0; j = m->next[j]) {
            if (j < r.blo) continue;
            if (j >= r.bhi) break;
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
        m->head = grow(m->head, &m->head_cap, ids, 8);
        m->next = grow(m->next, &m->next_cap, lb, 8);
        if (lb + 1 > m->len_cap) {
            for (int k = 0; k < 2; k++) {
                free(m->len[k]); free(m->touched[k]);
                m->len[k] = calloc(lb + 1, 8);
                m->touched[k] = malloc((lb + 1) * 8);
            }
            m->len_cap = lb + 1;
        }
        memset(m->head, 0xff, ids * 8);
        for (i64 j = lb - 1; j >= 0; j--) m->next[j] = m->head[b[j]], m->head[b[j]] = j;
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

static i64 signed_field(u32 w, int bits, int low) {
    i64 v = w >> low & ((1u << bits) - 1);
    return v - (v >> (bits - 1) << bits);
}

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

void store_shapes(const Store *s, i64 n, u32 *out) {
    for (i64 i = 0; i < n; out += s->rows[i++].n) if (s->rows[i].n) memcpy(out, s->rows[i].shape, s->rows[i].n * 4);
}

const Row *store_row(const Store *s, i64 row) { return &s->rows[row]; }

/* 短函数（≤ short）的立即常量多重集不同 */
int constants_differ(const Store *sa, i64 a, const Store *sb, i64 b, i64 most) {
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

/* 最长公共子序列的长度（按位并行，一次 64 条）。difflib 配上的不会比它多，用来提前淘汰。 */
static i64 common(Matcher *m, const Row *a, const Row *b) {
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

static double similarity(Matcher *m, const Row *a, const Row *b, double floor) {
    if (!a->n || !b->n) return 0;
    double total = a->n + b->n;
    if (2.0 * (a->n < b->n ? a->n : b->n) / total < floor) return 0;
    if (floor && !(a->full && b->full)) {                                /* 先按类别数个大概，多数到这里就淘汰了 */
        u32 most = 0;
        for (int k = 0; k < KINDS; k++) most += a->kinds[k] < b->kinds[k] ? a->kinds[k] : b->kinds[k];
        if (2.0 * most / total < floor) return 0;
    }
    u32 same = 0;
    for (u32 i = 0, j = 0; i < a->n && j < b->n;) {
        u32 x = a->sorted[i], y = b->sorted[j];
        same += x == y, i += x <= y, j += y <= x;
    }
    double upper = 2.0 * same / total;
    if (upper < 0.4 || upper < floor) return upper;
    if (floor && (upper = 2.0 * common(m, a, b) / total) < floor) return upper;
    run_blocks(m, a->shape, a->n, b->shape, b->n, 0, 0);
    i64 hit = 0;
    for (i64 k = 0; k < m->count; k++) hit += m->found[k].n;
    return 2.0 * hit / total;
}

static Matcher *scratch_matcher(void **scratch) { return *scratch ? *scratch : (*scratch = calloc(1, sizeof(Matcher))); }

typedef struct { const Store *a, *b; const i64 *x, *y; double floor, *out; } Scores;

static void one_score(void *ctx, i64 i, void **scratch) {
    Scores *s = ctx;
    s->out[i] = similarity(scratch_matcher(scratch), &s->a->rows[s->x[i]], &s->b->rows[s->y[i]], s->floor);
}

void scores(const Store *a, const Store *b, const i64 *x, const i64 *y, i64 n, double floor, double *out, int threads) {
    Scores s = {a, b, x, y, floor, out};
    parallel(one_score, &s, n, 256, threads, matcher_free);
}

double score(const Store *a, const Store *b, i64 x, i64 y) {
    static _Thread_local Matcher *m;
    if (!m) m = calloc(1, sizeof *m);
    return similarity(m, &a->rows[x], &b->rows[y], 0);
}

/* ---------------------------------------------------------------- 保序对齐 */

/* 第 g 个空隙：左 x[xo[g]..xo[g+1])，右 y[yo[g]..yo[g+1])。每个空隙输出若干 (左下标, 右下标, 相似度, 与次优的差)。
 * 低于 floor 的相似度不影响任何结论，算到上界就停。 */
typedef struct { i64 i, j; double sim, margin; } Aligned;
typedef struct { const Store *a, *b; const i64 *x, *xo, *y, *yo; double floor; Aligned *out; i64 *counts; } Gaps;

static int close_to(double a, double b) { return fabs(a - b) <= 1e-8 + 1e-5 * fabs(b); }

typedef struct { Gaps *g; const i64 *gap, *at; double **sims; } Cells;

static void one_cell(void *ctx, i64 k, void **scratch) {                 /* 一行（左侧一个函数对右侧全部） */
    Cells *c = ctx;
    Gaps *g = c->g;
    i64 gap = c->gap[k], i = c->at[k], m = g->yo[gap + 1] - g->yo[gap];
    const Row *x = &g->a->rows[g->x[g->xo[gap] + i]];
    for (i64 j = 0; j < m; j++)
        c->sims[gap][i * m + j] = similarity(scratch_matcher(scratch), x, &g->b->rows[g->y[g->yo[gap] + j]], g->floor);
}

static void one_gap(Gaps *g, i64 gap, const double *sims) {
    i64 n = g->xo[gap + 1] - g->xo[gap], m = g->yo[gap + 1] - g->yo[gap], w = m + 1, count = 0;
    double *t = calloc((n + 1) * w, 8);
    Aligned *out = g->out + g->xo[gap];
    for (i64 i = n - 1; i >= 0; i--)
        for (i64 j = m - 1; j >= 0; j--) {
            double s = sims[i * m + j], best = t[(i + 1) * w + j], y = t[i * w + j + 1];
            if (y > best) best = y;
            y = t[(i + 1) * w + j + 1] + (s >= g->floor ? s : -1);
            t[i * w + j] = y > best ? y : best;
        }
    for (i64 i = 0, j = 0; i < n && j < m;) {
        double s = sims[i * m + j], here = t[i * w + j];
        if (s >= g->floor && close_to(here, t[(i + 1) * w + j + 1] + s)) {
            double rival = 0;
            for (i64 k = 0; k < m; k++) if (k != j && sims[i * m + k] > rival) rival = sims[i * m + k];
            for (i64 k = 0; k < n; k++) if (k != i && sims[k * m + j] > rival) rival = sims[k * m + j];
            out[count++] = (Aligned){i, j, s, s - rival};
            i++, j++;
        } else if (close_to(here, t[(i + 1) * w + j])) i++;
        else j++;
    }
    g->counts[gap] = count;
    free(t);
}

typedef struct { Gaps *g; double **sims; } Solve;
static void solve(void *ctx, i64 gap, void **scratch) { Solve *s = ctx; one_gap(s->g, gap, s->sims[gap]); }

void align(const Store *a, const Store *b, const i64 *x, const i64 *xo, const i64 *y, const i64 *yo, i64 gaps, double floor,
           Aligned *out, i64 *counts, int threads) {
    Gaps g = {a, b, x, xo, y, yo, floor, out, counts};
    i64 rows = xo[gaps], *gap = malloc(rows * 8), *at = malloc(rows * 8);
    double **sims = malloc(gaps * sizeof *sims);
    for (i64 k = 0; k < gaps; k++) {
        i64 n = xo[k + 1] - xo[k];
        sims[k] = malloc(n * (yo[k + 1] - yo[k]) * 8);
        for (i64 i = 0; i < n; i++) gap[xo[k] + i] = k, at[xo[k] + i] = i;
    }
    Cells cells = {&g, gap, at, sims};
    parallel(one_cell, &cells, rows, 4, threads, matcher_free);
    Solve s = {&g, sims};
    parallel(solve, &s, gaps, 8, threads, NULL);
    for (i64 k = 0; k < gaps; k++) free(sims[k]);
    free(sims); free(gap); free(at);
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

/* 返回票数；*out 是连续的票，用完 release。 */
i64 votes(const Store *a, const Store *b, const i64 *x, const i64 *y, i64 n, i64 *counts, Vote **out, int threads) {
    Votes v = {a, b, x, y, malloc(n * sizeof(Vote *)), counts};
    parallel(one_vote, &v, n, 16, threads, matcher_free);
    i64 total = 0;
    for (i64 p = 0; p < n; p++) total += counts[p];
    *out = malloc((total + 1) * sizeof(Vote));
    total = 0;
    for (i64 p = 0; p < n; p++) {
        if (counts[p]) memcpy(*out + total, v.out[p], counts[p] * sizeof(Vote));
        total += counts[p];
        free(v.out[p]);
    }
    free(v.out);
    return total;
}

void release(void *p) { free(p); }
