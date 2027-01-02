/* 一个 kext 里每个寄存器、栈槽装的是什么：前向抽象解释。抽象值和各条规则的含义见 rewrite_flow.py 开头。
 * 抽象值都登记成编号（一样的值同一个号），比较只比编号。类、文字也是编号，由 Python 那边给。 */
#include <stdlib.h>
#include <string.h>

#include "decode.h"

typedef int32_t i32;
typedef __int128 i128;
typedef i32 V;                                                          /* 抽象值的编号；0 = 不知道，1 = 还没有任何来源 */

enum { UNKNOWN, BOTTOM };
enum { L, M, H };                                                       /* 把握 */
typedef enum { K_NONE, K_BOT, K_O, K_V, K_F, K_I, K_X, K_Y, K_C, K_S, K_P, K_N, K_A, K_E, K_Q, K_AT, K_FIELD } Kind;
/*  o 类 把握 | v 类 把握 a=位移 | f 类 a=槽偏移 把握 b=ldr | i、y 类 a=偏移 把握 | x 类 把握 | c a=值 | s a=位移 | p a=ldr b=基址种类
 *  n a=调用地址 | a a=ldr b=来源 | e a=函数 b=参数 | q b=对象 a=偏移 | 后两种只当表的键：地址、(类, 偏移)。没有类、没有 ldr 是 -1 */
enum { FROM_UNKNOWN, FROM_OBJECT };                                     /* p 的基址种类 */
enum { S_NONE, S_MERGE, S_HEAP, S_FIELD, S_DEREF, S_LOAD, S_INSIDE, S_ARG, S_RET = 64 };      /* a 的来源；S_ARG+n 是第 n 个参数，S_RET+n 是文字 n */

typedef struct { i128 a; i64 b; i32 cls; u8 k, conf; } Val;
typedef struct { i64 n, cap, width; char *at; } List;
typedef struct { V *at; i64 cap; List keys; } Table;                    /* 编号 → 值 + 1，0 是没有 */
typedef struct { u64 *key; i64 *value, cap, count; } Map;               /* 键（非 0）→ 值 */

static void *push(List *l, i64 width) {
    l->width = width;
    if (l->n == l->cap) l->cap = l->cap * 2 + 16, l->at = realloc(l->at, l->cap * width);
    return l->at + width * l->n++;
}
#define PUSH(list, type, ...) (*(type *)push(&(list), sizeof(type)) = (type)__VA_ARGS__)
#define AT(list, type, i) (((type *)(list).at)[i])

static u64 stir(u64 x) { x = (x ^ x >> 32) * 0x9e3779b97f4a7c15ull; return x ^ x >> 29; }

static i64 *map_at(Map *m, u64 key, int make) {
    if (make && 2 * (m->count + 1) > m->cap) {
        Map old = *m;
        m->cap = old.cap ? old.cap * 2 : 256, m->count = 0;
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

/* ---------------------------------------------------------------- 要问 Python 的，每样只问一次 */

typedef struct { i64 text, kind, cls, callback, allocator, forced; } Outside;      /* 外部函数：名字；返回什么（见 ext_result）；是不是注册回调的 */
enum { E_NONE, E_THIS, E_CAST, E_FIXED };
typedef struct { i64 text, cls, callback, forced; } Method;              /* 虚函数：诊断用的文字（-1 不用记）；返回的类 */
typedef struct {
    const i64 *(*chain)(i64 cls);                                       /* [祖先个数, 匿名堆结构的分配点, 类, 大小, 父类, 大小, …]，大小 -1 = 不明 */
    void (*outside)(u64 target, Outside *);
    void (*method)(i64 cls, i64 offset, Method *);
    i64 (*vtable)(u64 slot0), (*meta)(u64 object), (*heap)(u64 pc), (*writable)(u64 address);      /* → 类，-1 不是 */
    i64 (*constant)(u64 address, u64 *value);
    i64 (*table)(u64 pc, const u64 **targets);                          /* 跳转表 */
} Ask;

typedef struct { V regs[8]; } Args;
typedef struct { i64 f; Args args; } Seed;
typedef struct { i64 f, r; V v; } Pin;
typedef struct { i64 key, kind; V base, v; } Cell;                      /* 栈槽：base 0 是栈上位移 key，否则是对象 base 里偏移 key */
typedef struct { V regs[32]; i64 n; Cell *cell; } State;
typedef struct { State state[4]; int n, visits[4]; } Block;
typedef struct { i64 index; int which; } Todo;
typedef struct { u64 base; const u32 *w; i64 n, first; } Chunk;

typedef struct { u64 pc; i64 cls, offset, conf; } SlotSite;
typedef struct { u64 pc; i64 cls, offset, width, kind, conf; } FieldSite;      /* width -1：取成员地址 */
typedef struct { u64 pc; i64 cls, from, by; } Span;                /* from 当无符号数看，访问的是 from + by */
typedef struct { u64 pc; i64 cls, reg, conf; } RegUse;
typedef struct { u64 pc; i64 cls, lo, hi, reg, conf; } RegSite;
typedef struct { u64 pc; i64 v; } At;
typedef struct { u64 pc; i64 ldr, kind; } Indirect;                     /* kind：0 unk 1 obj 2 const 3 a */

typedef struct {
    Ask ask;
    Chunk *chunk; i64 chunks, count;
    Ins *ins; u8 *entry, *covered; u32 *leader, *seen, epoch;
    Val *val; i64 vals, val_cap; i32 *hash; i64 hash_cap;
    const i64 **chain; i64 chain_cap;
    Map outside, method, vtable, meta, heap, writable, constant, table, vimpl, new_slot, sets, seen_records, edge_at, prev_edge_at, ptmf, sticky;
    List outsides, methods, vimpls, new_slots, seeds, pins, members, edges, prev_edges;
    Table rets, prev_rets, fields, prev_fields, globals, prev_globals, nsrc, ret_pins, load_pins, pinned_ret, load_seeds, call_seeds, field_seeds;
    u8 *unknown_in, *escaped, *registered, *taken, *ctor;                /* 逐条指令 */
    Map unknown_voffs, prev_unknown_voffs;
    const i64 *callback;                                                /* 见 callbacks */
    int recording;
    i64 osmeta;
    List slot_sites, field_sites, field_spans, reg_uses, reg_sites, bases, ptmf_this, calls, indirect, unknown_src, named;
    List arena; i64 arena_block; List blocks, todo, walk; i32 *block_of; u32 *block_epoch, run;
    u64 f; V regs[32]; Cell *stack; i64 cells, stack_cap;
} Engine;

/* ---------------------------------------------------------------- 值 */

static V make(Engine *e, Kind k, i64 cls, i128 a, i64 b, int conf) {
    if (2 * (e->vals + 1) > e->hash_cap) {
        i64 cap = e->hash_cap ? e->hash_cap * 2 : 4096;
        free(e->hash), e->hash = calloc(cap, 4), e->hash_cap = cap;
        for (i64 i = 1; i < e->vals; i++) {
            Val *v = &e->val[i];
            u64 at = stir((u64)v->a ^ stir((u64)(v->a >> 64) * 31 + (u64)v->b * 7 + (u64)(u32)v->cls * 1000003 + v->k * 64 + v->conf)) & (cap - 1);
            while (e->hash[at]) at = (at + 1) & (cap - 1);
            e->hash[at] = i;
        }
    }
    u64 at = stir((u64)a ^ stir((u64)(a >> 64) * 31 + (u64)b * 7 + (u64)(u32)(i32)cls * 1000003 + k * 64 + conf)) & (e->hash_cap - 1);
    for (; e->hash[at]; at = (at + 1) & (e->hash_cap - 1)) {
        Val *v = &e->val[e->hash[at]];
        if (v->a == a && v->b == b && v->cls == cls && v->k == k && v->conf == conf) return e->hash[at];
    }
    if (e->vals == e->val_cap) e->val_cap = e->val_cap * 2 + 1024, e->val = realloc(e->val, e->val_cap * sizeof(Val));
    e->val[e->vals] = (Val){a, b, cls, k, conf};
    return e->hash[at] = e->vals++;
}
#define VAL(v) (e->val[v])
#define KIND(v) (e->val[v].k)
static V object(Engine *e, i64 cls, int conf) { return make(e, K_O, cls, 0, 0, conf); }
static V constant(Engine *e, i128 value) { return make(e, K_C, 0, value, 0, 0); }
static V address(Engine *e, i128 a) { return make(e, K_AT, 0, a, 0, 0); }
static V field(Engine *e, i64 cls, i128 offset) { return make(e, K_FIELD, cls, offset, 0, 0); }
static int least(int a, int b) { return a < b ? a : b; }

static i64 index_of(const Engine *e, i128 a) {                          /* 地址 → 第几条指令，不在代码里是 -1 */
    for (i64 i = 0; i < e->chunks; i++) {
        const Chunk *c = &e->chunk[i];
        if (a >= c->base && a < (i128)c->base + 4 * c->n) return c->first + (i64)((u64)a - c->base) / 4;
    }
    return -1;
}
static u64 pc_of(const Engine *e, i64 index) {
    const Chunk *c = e->chunk;
    while (index >= c->first + c->n) c++;
    return c->base + 4 * (index - c->first);
}
static u32 word_of(const Engine *e, i64 index) {
    const Chunk *c = e->chunk;
    while (index >= c->first + c->n) c++;
    return c->w[index - c->first];
}

/* ---- 表 */

static V got(const Table *t, V key) { return key < t->cap ? t->at[key] - 1 : -1; }      /* 没有是 -1 */
static V known(const Table *t, V key) { V v = got(t, key); return v < 0 ? UNKNOWN : v; }
static void set(Table *t, V key, V value) {
    if (key >= t->cap) {
        i64 cap = key * 2 + 1024;
        t->at = realloc(t->at, cap * sizeof(V));
        memset(t->at + t->cap, 0, (cap - t->cap) * sizeof(V)), t->cap = cap;
    }
    if (!t->at[key]) PUSH(t->keys, V, key);
    t->at[key] = value + 1;
}
static void empty(Table *t) {
    for (i64 i = 0; i < t->keys.n; i++) t->at[AT(t->keys, V, i)] = 0;
    t->keys.n = 0;
}
static int same_table(const Table *a, const Table *b) {
    if (a->keys.n != b->keys.n) return 0;
    for (i64 i = 0; i < a->keys.n; i++) if (got(b, AT(a->keys, V, i)) != got(a, AT(a->keys, V, i))) return 0;
    return 1;
}

/* 几类集合：(哪一类, 键) → 类的集合 */
enum { MEMBERS = 1, ALLOCS, SAME_FIELD };
static List *found_set(Engine *e, int which, V key, int build) {
    i64 *at = map_at(&e->sets, (u64)which << 40 | (u64)key, build);
    if (!at) return NULL;
    if (*at < 0) *at = e->members.n, PUSH(e->members, List, {0});
    return &AT(e->members, List, *at);
}
static void join_set(Engine *e, int which, V key, i64 cls) {
    List *l = found_set(e, which, key, 1);
    for (i64 i = 0; i < l->n; i++) if (AT(*l, i64, i) == cls) return;
    PUSH(*l, i64, cls);
}

/* ---- 类 */

static const i64 *chain_of(Engine *e, i64 cls) {
    if (cls >= e->chain_cap) {
        i64 cap = cls * 2 + 256;
        e->chain = realloc(e->chain, cap * 8);
        memset(e->chain + e->chain_cap, 0, (cap - e->chain_cap) * 8), e->chain_cap = cap;
    }
    if (!e->chain[cls]) e->chain[cls] = e->ask.chain(cls);
    return e->chain[cls];
}
static int derives(Engine *e, i64 cls, i64 base) {
    const i64 *c = chain_of(e, cls);
    for (i64 i = 0; i < c[0]; i++) if (c[2 + 2 * i] == base) return 1;
    return 0;
}
static i64 lca(Engine *e, i64 a, i64 b) {
    if (a == b) return a;
    if (a < 0 || b < 0) return -1;
    const i64 *c = chain_of(e, a);
    for (i64 i = 0; i < c[0]; i++) if (derives(e, b, c[2 + 2 * i])) return c[2 + 2 * i];
    return -1;
}
static i64 owner_of(Engine *e, i64 cls, i128 offset) {                  /* 这个偏移的字段属于哪个祖先 */
    const i64 *c = chain_of(e, cls);
    i64 best = cls;
    for (i64 i = 0; i < c[0]; i++) {
        i64 size = c[3 + 2 * i];
        if (size < 0 || size <= offset) break;
        best = c[2 + 2 * i];
    }
    return best;
}
static i64 most_derived(Engine *e, const List *found) {                 /* 同一条继承线上最远的那个；不在一条线上是 -1 */
    i64 best = -1, depth = -1;
    for (i64 i = 0; found && i < found->n; i++) {
        i64 c = AT(*found, i64, i), d = chain_of(e, c)[0];
        if (d > depth) best = c, depth = d;
    }
    for (i64 i = 0; best >= 0 && i < found->n; i++) if (lca(e, AT(*found, i64, i), best) != AT(*found, i64, i)) return -1;
    return best;
}
static u64 heap_site(Engine *e, i64 cls) { return chain_of(e, cls)[1]; }

static int is_heap(Engine *e, V v) { return KIND(v) == K_O && heap_site(e, VAL(v).cls); }
static int ident(Engine *e, V v) {
    Kind k = KIND(v);
    return ((k == K_P || k == K_A) && VAL(v).a >= 0) || k == K_N || k == K_E;
}

/* ---- 合流 */

static V join(Engine *e, V x, V y) {
    if (x == BOTTOM) return y;
    if (y == BOTTOM || x == y) return x;
    Val a = VAL(x), b = VAL(y);
    if (!x || !y || a.k != b.k) return UNKNOWN;
    i64 c;
    int conf = least(a.conf, b.conf);
    switch (a.k) {
    case K_O: return (c = lca(e, a.cls, b.cls)) >= 0 ? object(e, c, conf) : UNKNOWN;
    case K_V:
        if (a.a != b.a) return UNKNOWN;
        c = lca(e, a.cls, b.cls);
        return make(e, K_V, c, a.a, 0, c >= 0 ? conf : L);
    case K_F:
        if (a.a != b.a) return UNKNOWN;
        c = lca(e, a.cls, b.cls);
        return make(e, K_F, c, a.a, a.b == b.b ? a.b : -1, c >= 0 ? conf : L);
    case K_I:
        if (a.a != b.a) return UNKNOWN;
        return (c = lca(e, a.cls, b.cls)) >= 0 ? make(e, K_I, c, a.a, 0, conf) : UNKNOWN;
    case K_Y: return a.cls == b.cls && a.a == b.a ? make(e, K_Y, a.cls, a.a, 0, conf) : UNKNOWN;
    case K_X: return a.cls == b.cls ? make(e, K_X, a.cls, 0, 0, conf) : UNKNOWN;
    case K_P: return make(e, K_P, 0, -1, a.b == FROM_UNKNOWN || b.b == FROM_UNKNOWN ? FROM_UNKNOWN : a.b, 0);
    case K_A: return make(e, K_A, 0, -1, a.b == b.b ? a.b : S_MERGE, 0);
    default: return UNKNOWN;
    }
}

static V cap(Engine *e, V v, int conf) {                                /* 把握压到 conf 以下 */
    Val x = VAL(v);
    if (x.k != K_O && x.k != K_V && x.k != K_I && x.k != K_Y && x.k != K_X) return v;
    return x.conf <= conf ? v : make(e, x.k, x.cls, x.a, x.b, conf);
}

/* 类型不明的对象里某个字段的地址。经栈转手后再取值，仍认得出和直接取的是同一个字段。 */
static V field_address(Engine *e, V v, i128 offset) {
    V base = KIND(v) == K_Q ? (V)VAL(v).b : v;
    if (KIND(v) == K_Q) offset += VAL(v).a;
    return offset ? make(e, K_Q, 0, offset, base, 0) : base;
}

/* ---- 栈：按 (对象, 偏移) 排好 */

static i64 cell_at(Engine *e, V base, i64 key, int *hit) {
    i64 lo = 0, hi = e->cells;
    while (lo < hi) {
        i64 mid = (lo + hi) / 2;
        Cell *c = &e->stack[mid];
        if (c->base < base || (c->base == base && c->key < key)) lo = mid + 1; else hi = mid;
    }
    *hit = lo < e->cells && e->stack[lo].base == base && e->stack[lo].key == key;
    return lo;
}
static V stack_get(Engine *e, V base, i64 key) { int hit; i64 at = cell_at(e, base, key, &hit); return hit ? e->stack[at].v : UNKNOWN; }
static void stack_drop(Engine *e, i64 from, i64 to) {
    memmove(e->stack + from, e->stack + to, (e->cells - to) * sizeof(Cell)), e->cells -= to - from;
}
static void stack_put(Engine *e, V base, i64 key, V v) {                /* 不知道的不留 */
    int hit;
    i64 at = cell_at(e, base, key, &hit);
    if (!v) { if (hit) stack_drop(e, at, at + 1); return; }
    if (!hit) {
        if (e->cells == e->stack_cap) e->stack_cap = e->stack_cap * 2 + 64, e->stack = realloc(e->stack, e->stack_cap * sizeof(Cell));
        memmove(e->stack + at + 1, e->stack + at, (e->cells - at) * sizeof(Cell)), e->cells++;
        e->stack[at] = (Cell){key, 0, base, 0};
    }
    e->stack[at].v = v;
}
static void stack_forget(Engine *e, i64 after, i64 before, i64 except) {      /* 栈上 (after, before) 之间的，except 除外 */
    int hit;
    for (i64 at = cell_at(e, 0, after + 1, &hit); at < e->cells && !e->stack[at].base && e->stack[at].key < before;)
        if (e->stack[at].key == except) at++; else stack_drop(e, at, at + 1);
}

/* ---- 记录：每条指令看到的集合，去掉重复 */

static int fresh(Engine *e, u64 which, u64 a, u64 b) { i64 *at = map_at(&e->seen_records, stir(stir(which * 0x100000001b3ull ^ a) + b) | 1, 1); return *at < 0 ? (*at = 1) : 0; }
static void saw(Engine *e, u64 pc, V v) { if (e->recording && fresh(e, 1, pc, v)) PUSH(e->bases, At, {pc, v}); }

static void reg_site(Engine *e, u64 pc, V base, int index) {
    if (!e->recording) return;
    Val b = VAL(base), c = VAL(e->regs[index]);
    u64 who = (u64)b.cls << 8 | (u64)index << 3 | b.conf;
    if (fresh(e, 2, pc, who)) PUSH(e->reg_uses, RegUse, {pc, b.cls, index, b.conf});
    if (c.k == K_C && fresh(e, 3, pc, who ^ stir(e->regs[index]))) PUSH(e->reg_sites, RegSite, {pc, b.cls, (i64)c.a, (i64)(c.a >> 64), index, b.conf});
}

/* ---------------------------------------------------------------- 共享信息 */

static V member(Engine *e, V v) {                                       /* 指向外层对象内部的指针：那里嵌着哪个成员对象就换成那个类 */
    Val x = VAL(v);
    if (x.k != K_I) return v;
    i64 best = most_derived(e, found_set(e, MEMBERS, field(e, owner_of(e, x.cls, x.a), x.a), 0));
    return best >= 0 ? object(e, best, least(x.conf, M)) : v;
}
static i64 seed_of(Engine *e, i64 cls, i128 offset) {                   /* 登记过类型的字段，沿继承链找 */
    if (offset != (i64)offset) return -1;
    const i64 *c = chain_of(e, cls);
    for (i64 i = 0; i < c[0]; i++) { V v = got(&e->field_seeds, field(e, c[2 + 2 * i], offset)); if (v >= 0) return v; }
    return -1;
}
static V element(Engine *e, i64 cls, i128 offset) { i64 seed = seed_of(e, cls, offset); return seed >= 0 ? object(e, seed, M) : UNKNOWN; }
static V field_type(Engine *e, i64 cls, i128 offset) {
    i64 owner = owner_of(e, cls, offset), seed = seed_of(e, cls, offset);
    V key = field(e, owner, offset), v = known(&e->prev_fields, key);
    if (seed < 0) seed = got(&e->field_seeds, key);
    if (seed >= 0 && (!v || (KIND(v) == K_O && lca(e, VAL(v).cls, seed) == VAL(v).cls))) v = object(e, seed, M);      /* 类型流只推到基类时，登记的更具体 */
    return cap(e, v, M);
}
static void put(Engine *e, Table *t, V key, V v) { V old = got(t, key); set(t, key, old < 0 ? v : join(e, old, v)); }

static void escape(Engine *e, V v) {
    if (KIND(v) != K_C) return;
    i64 at = index_of(e, VAL(v).a);
    if (at >= 0 && e->entry[at] && !(VAL(v).a & 3)) e->escaped[at] = 1;
}
static void alias(Engine *e, V old, V new) {                            /* 同一个对象的其它副本一起换 */
    for (int r = 0; r < 31; r++) if (e->regs[r] == old) e->regs[r] = new;
    for (i64 i = 0; i < e->cells; i++) if (e->stack[i].v == old) e->stack[i].v = new;
}
static void clobber(Engine *e, V result) {
    memset(e->regs + 1, 0, 18 * sizeof(V));
    e->regs[30] = UNKNOWN, e->regs[0] = result;
}
static Args arguments(Engine *e) {
    Args a;
    for (int r = 0; r < 8; r++) a.regs[r] = KIND(e->regs[r]) == K_Q ? UNKNOWN : e->regs[r];
    return a;
}
static void pass_stack(Engine *e, const V *args, int n) {               /* 栈地址传出去：这个地址往上的缓冲区都可能被改 */
    i128 low = 0;
    int some = 0, hit;
    for (int i = 0; i < n; i++) if (KIND(args[i]) == K_S && (!some || VAL(args[i]).a < low)) low = VAL(args[i]).a, some = 1;
    if (some) e->cells = cell_at(e, 0, (i64)low - 7, &hit);
}

/* 登记的结构体指针（flow_sticky）：已知调用点传来的类型不被别处的“不知道”冲掉 */
static int sticky(Engine *e, V v) { return KIND(v) == K_O && map_get(&e->sticky, (u64)VAL(v).cls + 1) >= 0; }

static void edge(Engine *e, i64 target, Args args, int conf) {
    for (int r = 0; r < 8; r++) {
        V v = member(e, args.regs[r]);
        Kind k = KIND(v);
        args.regs[r] = v == BOTTOM || k == K_C ? v : k == K_O || k == K_V || k == K_I || k == K_X ? cap(e, v, conf) : UNKNOWN;
    }
    i64 *at = map_at(&e->edge_at, target + 1, 1);
    if (*at < 0) { *at = e->edges.n, PUSH(e->edges, Args, args); return; }
    for (int r = 0; r < 8; r++) { V old = AT(e->edges, Args, *at).regs[r], new = args.regs[r], v = sticky(e, old) && !sticky(e, new) ? old : sticky(e, new) && !sticky(e, old) ? new : join(e, old, new); AT(e->edges, Args, *at).regs[r] = v; }
}

static V built(Engine *e, u64 pc) {                                     /* 这个调用返回的对象后来写了哪个类的虚表 */
    i64 best = most_derived(e, found_set(e, ALLOCS, address(e, pc), 0));
    return best >= 0 ? object(e, best, M) : UNKNOWN;
}

/* 注册回调的函数。表：第 k 种从 callback[k] 起，[几个回调, (回调在第几个参数, 几个实参, 各实参的来源…)…]；来源 ≥0 是第几个参数，-1 不知道，其余是 -2-类 */
static void callbacks(Engine *e, i64 which, const Args *args) {
    int used = 0;
    if (which >= 0) {
        const i64 *at = e->callback + e->callback[which];
        for (i64 n = *at++; n; n--) {
            V fn = args->regs[at[0]];
            i64 many = at[1], target = KIND(fn) == K_C ? index_of(e, VAL(fn).a) : -1;
            used |= 1 << at[0];
            if (target >= 0 && e->entry[target]) {
                Args given = {{0}};
                e->registered[target] = 1;
                for (i64 i = 0; i < many; i++) given.regs[i] = at[2 + i] >= 0 ? args->regs[at[2 + i]] : at[2 + i] == -1 ? UNKNOWN : object(e, -2 - at[2 + i], M);
                edge(e, target, given, M);
            }
            at += 2 + many;
        }
    }
    for (int r = 0; r < 8; r++) if (!(used >> r & 1)) escape(e, args->regs[r]);
}

#define ASKED(map, key, ...) ({ i64 *_at = map_at(&e->map, (u64)(key) + 1, 1); if (*_at < 0) { i64 _v = (__VA_ARGS__); *map_at(&e->map, (u64)(key) + 1, 1) = _v + 1; } map_get(&e->map, (u64)(key) + 1) - 1; })
static int narrow(i128 a) { return a >= 0 && a < ((i128)1 << 64) - 1; }
static i64 vtable_class(Engine *e, i128 a) { return narrow(a) ? ASKED(vtable, a, e->ask.vtable((u64)a)) : -1; }
static i64 meta_class(Engine *e, i128 a) { return narrow(a) ? ASKED(meta, a, e->ask.meta((u64)a)) : -1; }

static const Outside *outside(Engine *e, u64 target) {
    i64 at = ASKED(outside, target, ({ Outside o; e->ask.outside(target, &o); PUSH(e->outsides, Outside, o); e->outsides.n - 1; }));
    return &AT(e->outsides, Outside, at);
}
static const Method *method(Engine *e, i64 cls, i64 offset) {
    i64 at = ASKED(method, field(e, cls, offset), ({ Method m; e->ask.method(cls, offset, &m); PUSH(e->methods, Method, m); e->methods.n - 1; }));
    return &AT(e->methods, Method, at);
}

/* ---------------------------------------------------------------- 单条指令 */

static V loaded(Engine *e, u64 pc, V base, i64 offset) {
    Val b = VAL(base);
    V v;
    switch (b.k) {
    case K_NONE: return offset ? make(e, K_P, 0, pc, FROM_UNKNOWN, 0) : make(e, K_A, 0, pc, S_NONE, 0);
    case K_S: return stack_get(e, 0, (i64)b.a + offset);
    case K_X:                                                           /* 成员数组元素：同一函数里先存后取 */
        if ((v = stack_get(e, base, offset)) || (v = element(e, b.cls, offset))) return v;
        break;
    case K_Y:
        if ((v = element(e, b.cls, b.a + offset))) return v;
        break;
    case K_O: case K_I: {
        i128 at = (b.k == K_I ? b.a : 0) + offset;
        if (b.k == K_O && !offset && heap_site(e, b.cls)) return (v = field_type(e, b.cls, 0)) ? v : make(e, K_A, 0, pc, S_HEAP, 0);      /* 匿名结构的头 8 字节是普通字段，不是虚表 */
        if (!at) return make(e, K_V, b.cls, 0, 0, b.conf);
        V m = member(e, make(e, K_I, b.cls, at, 0, b.conf));
        if (KIND(m) == K_O) return make(e, K_V, VAL(m).cls, 0, 0, VAL(m).conf);      /* 成员对象的虚表指针 */
        if ((v = field_type(e, b.cls, at))) return v;
        break;
    }
    case K_V: return make(e, K_F, b.cls, b.a + offset, pc, b.conf);
    case K_C: {
        i128 a = b.a + offset;
        if (!offset && meta_class(e, b.a) >= 0) return make(e, K_V, e->osmeta, 0, 0, M);      /* 元类对象是 OSMetaClass 的子类实例 */
        if ((v = known(&e->prev_globals, address(e, a)))) return cap(e, v, M);
        if (narrow(a)) {
            i64 at = ASKED(constant, a, ({ u64 x; e->ask.constant((u64)a, &x) ? constant(e, x) : -1; }));
            if (at >= 0) return at;
        }
        break;
    }
    case K_P: case K_F: case K_A: case K_N: case K_E:
        if (ident(e, base) && (v = stack_get(e, base, offset))) return v;      /* 对象类型不明，但同一函数里刚往这个字段存过类型明确的对象 */
        if (!offset) {                                                  /* 可能是虚表，也可能是指针的指针 */
            i64 from = b.k == K_E ? S_ARG + b.b : b.k == K_P ? (b.b == FROM_OBJECT ? S_FIELD : S_LOAD) : S_DEREF;
            if (b.k == K_N) from = got(&e->nsrc, address(e, b.a)), from = from < 0 ? S_INSIDE : S_RET + from;
            return make(e, K_A, 0, pc, from, 0);
        }
        return b.k == K_A ? make(e, K_F, -1, offset, pc, L) : make(e, K_P, 0, pc, FROM_UNKNOWN, 0);
    case K_Q: return make(e, K_P, 0, pc, FROM_UNKNOWN, 0);
    default: break;
    }
    return make(e, K_P, 0, pc, FROM_OBJECT, 0);
}

static void stored(Engine *e, int rn, V base, i64 offset, V v) {
    Val b = VAL(base);
    if (b.k == K_S) {
        i64 key = (i64)b.a + offset;
        stack_forget(e, key - 8, key + 8, key);
        stack_put(e, 0, key, v);
        return;
    }
    if (b.k == K_X) { stack_put(e, base, offset, v); return; }
    int heap = is_heap(e, base);
    i64 cls = KIND(v) == K_C ? vtable_class(e, VAL(v).a) : -1;
    if (!offset && cls >= 0) {                                          /* 写虚表 = 构造：基址就是这个类的对象 */
        V now = object(e, cls, H);
        if (b.k == K_I) join_set(e, MEMBERS, field(e, owner_of(e, b.cls, b.a), b.a), cls);
        if (heap) join_set(e, ALLOCS, address(e, heap_site(e, b.cls)), cls), alias(e, base, now);
        else if (ident(e, base)) {
            if (b.k == K_E && !b.b) e->ctor[index_of(e, b.a)] = 1;
            if (b.k == K_N) join_set(e, ALLOCS, address(e, b.a), cls);
            alias(e, base, now);
        } else if (b.k == K_O && b.cls != cls && lca(e, b.cls, cls) == b.cls) alias(e, base, now);      /* 基类构造返回 this 后写子类虚表 */
        e->regs[rn] = now;
        return;
    }
    if (heap) {                                                         /* 存进去的东西类型不明（空指针除外）就不再认这个字段 */
        if (KIND(v) != K_C || VAL(v).a) put(e, &e->fields, field(e, b.cls, offset), KIND(v) == K_O ? cap(e, v, M) : UNKNOWN);
        return;
    }
    if (ident(e, base)) stack_put(e, base, offset, KIND(v) == K_O ? cap(e, v, M) : UNKNOWN);
    if (b.k == K_O && offset && cls >= 0) join_set(e, MEMBERS, field(e, owner_of(e, b.cls, offset), offset), cls);      /* 直接写 [外层+偏移] 的成员虚表 */
    if (KIND(v) != K_O) return;
    if (b.k == K_O || b.k == K_I) {
        i128 at = (b.k == K_I ? b.a : 0) + offset;
        put(e, &e->fields, field(e, owner_of(e, b.cls, at), at), cap(e, v, M));
    }
    if (b.k == K_C && narrow(b.a + offset) && ASKED(writable, b.a + offset, e->ask.writable((u64)(b.a + offset))) > 0) put(e, &e->globals, address(e, b.a + offset), cap(e, v, M));
}

static void memory(Engine *e, u64 pc, u32 word, const Ins *d) {
    V *regs = e->regs;
    int size = d->size, simd = d->rd == NONE && word >> 26 & 1, pair = d->form == PAIR || d->form == PAIRPRE || d->form == PAIRPOST;
    if (d->form == LITERAL) { if (d->rd != NONE) regs[d->rd] = UNKNOWN; return; }
    V base = regs[d->rn];
    Kind k = KIND(base);
    if (d->form == INDEX) {
        int index = (int)d->value;
        saw(e, pc, base);
        if ((k == K_O || k == K_X) && index != 31 && !(word >> 12 & 1)) reg_site(e, pc, base, index);
        if (d->load && d->rd != NONE) regs[d->rd] = k == K_I && size == 8 && !simd ? element(e, VAL(base).cls, VAL(base).a) : UNKNOWN;      /* &对象->数组 再加下标 */
        if (!d->load) pass_stack(e, &base, 1);
        return;
    }
    if (d->form == EXCLUSIVE) {
        if (d->load && d->rd != NONE && d->rd != 31) regs[d->rd] = UNKNOWN;
        if (d->rm != NONE && d->rm != 31) regs[d->rm] = UNKNOWN;
        return;
    }
    saw(e, pc, base);
    i64 at = d->form == POST || d->form == PAIRPOST || d->form == MULTI ? 0 : d->value;
    Val b = VAL(base);
    if (e->recording) {
        if ((k == K_O && at > 0) || (k == K_X && at >= 0)) PUSH(e->field_sites, FieldSite, {pc, b.cls, at, size * (pair ? 2 : 1), k, b.conf});
        if (k == K_I || k == K_Y) PUSH(e->field_spans, Span, {pc, b.cls, (i64)b.a, at + (pair ? size : 0)});
        if (d->load && !simd && size == 8) {
            if (k == K_V) for (int i = 0; i <= pair; i++) PUSH(e->slot_sites, SlotSite, {pc, b.cls, (i64)b.a + at + i * size, b.conf});
            else if (k == K_A && at && !pair) {
                PUSH(e->slot_sites, SlotSite, {pc, -1, at, L});
                PUSH(e->unknown_src, At, {pc, b.b});
            }
        }
    }
    if (d->load) {
        for (int i = 0; i < 2; i++) {
            u8 r = i ? d->rm : d->rd;
            if (r == NONE || r == 31) continue;
            if (size != 8 || d->narrow || simd) { regs[r] = UNKNOWN; continue; }
            V here = address(e, pc), v;
            i64 seed = i ? -1 : got(&e->load_seeds, here);
            v = regs[r] = seed >= 0 ? object(e, seed, M) : loaded(e, pc, base, at + i * size);
            if (KIND(v) == K_P && !i && (seed = got(&e->load_pins, here)) >= 0) regs[r] = object(e, seed, M);
            if ((ident(e, base) || k == K_Q) && (KIND(v) == K_P || KIND(v) == K_O)) {      /* 同一个未知对象的同一个字段，处处同一个类型 */
                V key = field_address(e, base, at + i * size);
                if (KIND(regs[r]) == K_O) join_set(e, SAME_FIELD, key, VAL(regs[r]).cls);
                else {
                    List *told = found_set(e, SAME_FIELD, key, 0);
                    if (told && told->n == 1) regs[r] = object(e, AT(*told, i64, 0), M);
                }
            }
        }
    } else {
        if (size == 8 && !simd && d->form != MULTI) {
            for (int i = 0; i <= pair; i++) {
                u8 r = i ? d->rm : d->rd;
                if (r != NONE) stored(e, d->rn, base, at + i * size, r == 31 ? constant(e, 0) : regs[r]);
            }
        } else if (k == K_S) {
            i64 lo = (i64)b.a + at;
            stack_forget(e, lo - 8, lo + size * (pair ? 2 : 1), INT64_MIN);
        }
        if (base && k != K_S && !simd)
            for (int i = 0; i < 2; i++) { u8 r = i ? d->rm : d->rd; if (r != NONE && r != 31) escape(e, regs[r]); }
    }
    if (d->form == PRE || d->form == POST || d->form == PAIRPRE || d->form == PAIRPOST || (d->form == MULTI && word >> 23 & 1)) {      /* 回写 */
        V now = regs[d->rn], to = UNKNOWN;
        Val x = VAL(now);
        i64 by = d->value;
        if (x.k == K_S || x.k == K_C) to = make(e, x.k, 0, x.a + by, 0, 0);
        else if (x.k == K_I && x.a + by >= 0) to = x.a + by ? make(e, K_I, x.cls, x.a + by, 0, x.conf) : object(e, x.cls, x.conf);      /* 把次级子对象指针原地改回主对象指针 */
        else if (x.k == K_O && by > 0) to = make(e, K_I, x.cls, by, 0, x.conf);
        else if (ident(e, now) || x.k == K_Q) to = field_address(e, now, by);
        regs[d->rn] = to;
    }
}

static void add_immediate(Engine *e, u64 pc, const Ins *d) {
    if (d->flags) { if (d->rd != 31) e->regs[d->rd] = UNKNOWN; return; }
    V v = e->regs[d->rn], to = UNKNOWN;
    Val x = VAL(v);
    i64 imm = d->value;
    saw(e, pc, v);
#define SPAN(by) if (e->recording) PUSH(e->field_spans, Span, {pc, x.cls, (i64)x.a, by})
    if (d->wide) switch (x.k) {
    case K_C: case K_S: to = make(e, x.k, 0, d->sub ? x.a - imm : x.a + imm, 0, 0); break;
    case K_O:
        if (d->sub) break;
        if (!imm) { to = v; break; }
        to = make(e, K_I, x.cls, imm, 0, x.conf);
        if (e->recording) PUSH(e->field_sites, FieldSite, {pc, x.cls, imm, -1, K_O, x.conf});
        break;
    case K_X:                                                           /* &对象->数组[下标] */
        if (!d->sub && imm && e->recording) PUSH(e->field_sites, FieldSite, {pc, x.cls, imm, -1, K_X, x.conf});
        break;
    case K_I:
        if (!d->sub) { to = make(e, K_I, x.cls, x.a + imm, 0, x.conf); SPAN(imm); }
        else if (imm <= x.a) {                                          /* 次级基类子对象指针减回主对象 */
            to = x.a == imm ? object(e, x.cls, x.conf) : make(e, K_I, x.cls, x.a - imm, 0, x.conf);
            SPAN(-imm);
        }
        break;
    case K_Y: if (!d->sub && imm) SPAN(imm); break;
    case K_V: if (!d->sub) to = make(e, K_V, x.cls, x.a + imm, 0, x.conf); break;
    case K_E: case K_N: case K_P: case K_Q: if (x.k != K_P || x.a >= 0) to = field_address(e, v, d->sub ? -(i128)imm : imm); break;
    default: break;
    }
    e->regs[d->rd] = to;
}

static void add_register(Engine *e, u64 pc, const Ins *d) {
    V to = UNKNOWN;
    if (!d->sub && !d->flags)
        for (int i = 0; i < 2; i++) {
            u8 x = i ? d->rm : d->rn, y = i ? d->rn : d->rm;
            V base = e->regs[x], other = y == 31 ? UNKNOWN : e->regs[y];
            Val b = VAL(base);
            if (x != 31) saw(e, pc, base);
            if (b.k == K_O || b.k == K_X) {
                if (KIND(other) == K_C && VAL(other).a >= 0x100) to = b.k == K_O ? make(e, K_I, b.cls, VAL(other).a, 0, b.conf) : UNKNOWN;      /* 小常量是数组下标，不是字段偏移 */
                else to = make(e, K_X, b.cls, 0, 0, b.conf);
                if (y != 31) reg_site(e, pc, base, y);
                break;
            }
            if ((b.k == K_I || b.k == K_Y) && y != 31 && KIND(other) != K_C) { to = make(e, K_Y, b.cls, b.a, 0, b.conf); break; }      /* 内嵌数组[下标] */
        }
    if (d->rd != 31 || !d->flags) e->regs[d->rd] = to;
}

static i64 bitmask(u32 x) {                                             /* orr wD, wzr, #位图 的值；不合法是 -1 */
    u32 n = x >> 22 & 1, rotate = x >> 16 & 63, ones = x >> 10 & 63, inverted = ~ones & 63;
    if (n || !inverted) return -1;
    int length = 31 - __builtin_clz(inverted);
    if (length < 1) return -1;
    u32 size = 1u << length, levels = size - 1;
    if ((ones & levels) == levels) return -1;
    u64 pattern = (1ull << ((ones & levels) + 1)) - 1, value = 0;
    if ((rotate &= levels)) pattern = (pattern >> rotate | pattern << (size - rotate)) & ((1ull << size) - 1);
    for (u32 i = 0; i < 32; i += size) value |= pattern << i;
    return value;
}

static void call(Engine *e, u64 pc, u64 target) {
    Args args = arguments(e);
    i64 inside = index_of(e, target);
    V here = address(e, pc), result, b = args.regs[0];
    const Outside *o = NULL;
    if (e->recording && map_get(&e->ptmf, target + 1) >= 0 && fresh(e, 4, pc, b)) PUSH(e->ptmf_this, At, {pc, b});
    pass_stack(e, args.regs, 8);
    if (inside >= 0) {
        if (e->entry[inside]) edge(e, inside, args, M);
        result = cap(e, known(&e->prev_rets, address(e, target)), M);
        for (int r = 0; r < 8; r++) escape(e, args.regs[r]);
    } else {
        o = outside(e, target);
        i64 cls = -1;
        result = UNKNOWN;
        if (o->forced >= 0) result = object(e, o->forced, M);
        else if (o->kind == E_THIS) result = KIND(b) == K_O ? b : UNKNOWN;
        else if (o->kind == E_CAST) { if (KIND(args.regs[1]) == K_C && (cls = meta_class(e, VAL(args.regs[1]).a)) >= 0) result = object(e, cls, H); }
        else if (o->kind == E_FIXED) result = object(e, o->cls, H);
        callbacks(e, o->callback, &args);
        if (!result && e->recording) set(&e->nsrc, here, o->text);
    }
    if (inside >= 0 && KIND(result) == K_O && e->ctor[inside]) {         /* 只有构造函数返回的才是 this；普通方法返回别的对象不能反过来改 this 的类型 */
        Val x = VAL(b);
        i64 cls = VAL(result).cls;
        int heap = is_heap(e, b);
        if ((ident(e, b) || (heap && cls != x.cls)) && !is_heap(e, result)) {
            if (x.k == K_E && !x.b) e->ctor[index_of(e, x.a)] = 1;
            if (x.k == K_N) join_set(e, ALLOCS, address(e, x.a), cls);
            else if (heap) join_set(e, ALLOCS, address(e, heap_site(e, x.cls)), cls);
            alias(e, b, result);                                        /* new 之后调构造：同一对象的其它副本一起换 */
        }
        if (x.k == K_I) join_set(e, MEMBERS, field(e, owner_of(e, x.cls, x.a), x.a), cls);
    }
    if (!result) result = built(e, pc);
    if (!result && o && o->allocator && KIND(b) == K_C && !found_set(e, ALLOCS, here, 0)) result = object(e, ASKED(heap, pc, e->ask.heap(pc)), M);
    i64 seed = got(&e->call_seeds, here);
    if (seed >= 0) result = object(e, seed, M);
    if (!result && (seed = got(&e->ret_pins, here)) >= 0) result = object(e, seed, M);
    clobber(e, result ? result : make(e, K_N, 0, pc, 0, 0));
}

static V call_through(Engine *e, u64 pc, int rn) {
    V fn = e->regs[rn];
    Args args = arguments(e);
    Val f = VAL(fn);
    if (f.k != K_F) {
        if (f.k == K_C) {                                              /* 从固定虚表取的函数（super::）：实参照直接调用传进去 */
            i64 inside = index_of(e, f.a);
            if (inside >= 0 && e->entry[inside]) edge(e, inside, args, M);
        }
        if (e->recording) PUSH(e->indirect, Indirect, {pc, f.k == K_P ? (i64)f.a : -1, f.k == K_P ? f.b : f.k == K_C ? 2 : f.k == K_A ? 3 : 0});
        for (int r = 0; r < 8; r++) escape(e, args.regs[r]);
        return UNKNOWN;
    }
    if (f.b != -1 && e->recording) PUSH(e->calls, At, {f.b, pc});
    if (f.cls < 0) *map_at(&e->unknown_voffs, address(e, f.a), 1) = 1;
    else {
        i64 at = f.a == (u32)f.a ? map_get(&e->vimpl, (u64)(f.cls + 1) << 32 | (u32)f.a) : -1;
        Args given = args;
        given.regs[0] = BOTTOM;                                         /* 虚派发：x0 是实现所属类的实例，不拿接收者类型去合 */
        if (at >= 0) for (const i64 *g = &AT(e->vimpls, i64, at); *g >= 0; g++) edge(e, *g, given, M);
    }
    const Method *m = method(e, f.cls, (i64)f.a);
    callbacks(e, m->callback, &args);
    if (m->text >= 0 && e->recording) set(&e->nsrc, address(e, pc), m->text);
    return m->forced >= 0 ? object(e, m->forced, M) : m->cls >= 0 ? object(e, m->cls, M) : UNKNOWN;
}

static void step(Engine *e, i64 index, u64 pc) {
    const Ins *d = &e->ins[index];
    V *regs = e->regs, v;
    switch (d->op) {
    case MEM: memory(e, pc, word_of(e, index), d); break;
    case ADRP: case ADR: regs[d->rd] = d->rd == 31 ? UNKNOWN : constant(e, (u64)d->value); break;
    case ADDI: add_immediate(e, pc, d); break;
    case MOVR: if (d->rd != 31) regs[d->rd] = !d->wide ? UNKNOWN : d->rm == 31 ? constant(e, 0) : regs[d->rm]; break;
    case MOVZ: case MOVN: if (d->rd != 31) regs[d->rd] = constant(e, (u64)d->value); break;
    case MOVK:
        v = regs[d->rd];
        regs[d->rd] = KIND(v) == K_C ? constant(e, (VAL(v).a & ~((i128)0xffff << 16 * d->hw)) | (i128)d->value << 16 * d->hw) : UNKNOWN;
        break;
    case ADDR: add_register(e, pc, d); break;
    case BL: call(e, pc, (u64)d->value); break;
    case BLR: {
        pass_stack(e, regs, 8);
        v = call_through(e, pc, d->rn);
        i64 seed = got(&e->call_seeds, address(e, pc));
        if (seed >= 0) v = object(e, seed, M);
        clobber(e, v ? v : make(e, K_N, 0, pc, 0, 0));
        break;
    }
    case OTHER: {
        u32 w = word_of(e, index), kind = w & 0xffe08000;
        int base = w >> 10 & 31;
        v = UNKNOWN;
        if ((kind == 0x9b000000 || kind == 0x9b200000 || kind == 0x9ba00000) && base != 31) {      /* madd 一类：this + 下标×步长 */
            Val b = VAL(regs[base]);
            if (b.k == K_O || b.k == K_X) v = make(e, K_X, b.cls, 0, 0, b.conf);
        } else if ((w & 0x7f8003e0) == 0x320003e0 && (w & 31) != 31) {
            i64 c = bitmask(w);
            if (c >= 0) v = constant(e, c);
        }
        for (int r = 0; r < 32; r++) if (d->writes >> r & 1) regs[r] = v;
        break;
    }
    default: break;
    }
}

/* ---------------------------------------------------------------- 一个函数 */

static const u64 *jump_table(Engine *e, u64 pc, i64 *n) {
    static _Thread_local const u64 *at;
    i64 *known = map_at(&e->table, pc, 1);
    if (*known < 0) {
        *n = e->ask.table(pc, &at);
        u64 *copy = memcpy(malloc((*n + 1) * 8), &(u64){*n}, 8);
        if (*n) memcpy(copy + 1, at, *n * 8);
        *map_at(&e->table, pc, 1) = (i64)copy;
    }
    const u64 *copy = (const u64 *)map_get(&e->table, pc);
    *n = copy[0];
    return copy + 1;
}

/* 从 f 出发可达的指令与块首。跳到别的函数入口 = 尾调用，不跟。 */
static void explore(Engine *e, i64 f) {
    List *todo = &e->walk;
    e->epoch++, todo->n = 0;
    e->leader[f] = e->epoch;
    PUSH(*todo, i64, f);
    while (todo->n) {
        for (i64 at = AT(*todo, i64, --todo->n); at >= 0 && at < e->count && e->seen[at] != e->epoch;) {
            const Ins *d = &e->ins[at];
            u64 pc = pc_of(e, at);
            e->seen[at] = e->epoch, e->covered[at] = 1;
            if (d->op == B || d->op == BCOND || d->op == CBZ || d->op == TBZ) {
                i64 to = index_of(e, (u64)d->value), next = index_of(e, pc + 4);
                if (to >= 0 && (!e->entry[to] || to == f)) { e->leader[to] = e->epoch; PUSH(*todo, i64, to); }
                if (d->op != B && next >= 0) { e->leader[next] = e->epoch; PUSH(*todo, i64, next); }
                break;
            }
            if (d->op == BR) {
                i64 n;
                const u64 *to = jump_table(e, pc, &n);
                for (i64 i = 0; i < n; i++) {
                    i64 at2 = index_of(e, to[i]);
                    if (at2 >= 0 && (!e->entry[at2] || at2 == f)) { e->leader[at2] = e->epoch; PUSH(*todo, i64, at2); }
                }
                break;
            }
            if (d->op == RETURN || d->op == STOP) break;
            at = index_of(e, pc + 4);
            if (at >= 0 && e->entry[at] && at != f) break;
        }
    }
}

static Args entry_args(Engine *e, i64 f, V *regs) {
    Args acc;
    const Args *edge = NULL;
    i64 at = map_get(&e->prev_edge_at, f + 1), first = -1, some = 0;
    if (at >= 0) edge = &AT(e->prev_edges, Args, at);
    for (i64 lo = 0, hi = e->seeds.n; lo < hi || (first = lo, 0);) { i64 mid = (lo + hi) / 2; if (AT(e->seeds, Seed, mid).f < f) lo = mid + 1; else hi = mid; }
#define EACH_SEED(s) for (const Seed *s = &AT(e->seeds, Seed, first); s < &AT(e->seeds, Seed, e->seeds.n) && s->f == f; s++)
    EACH_SEED(s) {
        Args given = s->args;
        if (!some) acc = given; else for (int r = 0; r < 8; r++) acc.regs[r] = join(e, acc.regs[r], given.regs[r]);
        some = 1;
    }
    if (edge) {
        if (!some) acc = *edge; else for (int r = 0; r < 8; r++) acc.regs[r] = join(e, acc.regs[r], edge->regs[r]);
        some = 1;
    }
    i64 slots = map_get(&e->new_slot, f + 1);
    if (slots >= 0 && some)
        for (const i64 *off = &AT(e->new_slots, i64, slots); *off >= 0; off++)
            if (map_get(&e->prev_unknown_voffs, address(e, *off)) >= 0) { memset(acc.regs + 1, 0, 7 * sizeof(V)); break; }      /* 有接收者不明的同槽虚调用：参数不能只看已知调用点 */
    if (e->unknown_in[f] || e->escaped[f] || !some || (e->taken[f] && !e->registered[f])) {
        V this = BOTTOM;                                                /* 虚表槽函数：参数可以被未知调用点污染，但 this 永远是该虚表所属类（或其子类）的实例 */
        EACH_SEED(s) { V v = s->args.regs[0]; if (KIND(v) == K_O) this = this == BOTTOM ? v : join(e, this, v); }
        if (this == BOTTOM && !e->unknown_in[f] && edge && KIND(edge->regs[0]) == K_O) this = edge->regs[0];
        memset(&acc, 0, sizeof acc);
        if (this != BOTTOM) acc.regs[0] = this;
    }
    for (int r = 1; edge && r < 8; r++) if (sticky(e, edge->regs[r])) acc.regs[r] = edge->regs[r];
    for (i64 lo = 0, hi = e->pins.n; lo < hi || (first = lo, 0);) { i64 mid = (lo + hi) / 2; if (AT(e->pins, Pin, mid).f < f) lo = mid + 1; else hi = mid; }
    for (; first < e->pins.n && AT(e->pins, Pin, first).f == f; first++) acc.regs[AT(e->pins, Pin, first).r] = AT(e->pins, Pin, first).v;
    if (regs) {
        memset(regs, 0, 32 * sizeof(V));
        for (int r = 0; r < 8; r++) regs[r] = acc.regs[r] <= BOTTOM ? make(e, K_E, 0, pc_of(e, f), r, 0) : acc.regs[r];
        regs[31] = make(e, K_S, 0, 0, 0, 0);
    }
    return acc;
}

/* 存状态的内存：一个函数用完就从头再用 */
static Cell *room(Engine *e, i64 n) {
    enum { SIZE = 1 << 14 };
    if (!e->arena.n || AT(e->arena, List, e->arena_block).n + n > AT(e->arena, List, e->arena_block).cap) {
        if (e->arena.n) e->arena_block++;
        if (e->arena_block >= e->arena.n) PUSH(e->arena, List, {0});
        List *l = &AT(e->arena, List, e->arena_block);
        l->n = 0;
        if (l->cap < n || !l->at) l->cap = n > SIZE ? n : SIZE, l->at = realloc(l->at, l->cap * sizeof(Cell));
    }
    List *l = &AT(e->arena, List, e->arena_block);
    l->n += n;
    return (Cell *)l->at + l->n - n;
}
static State keep(Engine *e) {
    State s = {.n = e->cells, .cell = room(e, e->cells)};
    memcpy(s.regs, e->regs, sizeof s.regs), memcpy(s.cell, e->stack, e->cells * sizeof(Cell));
    return s;
}

/* 旧状态与现在的合流。返回 0 = 旧的已经盖住；1 = 变了；写进 *out */
static int join_state(Engine *e, const State *old, State *out) {
    int changed = 0;
    for (int r = 0; r < 32; r++) out->regs[r] = old->regs[r] == e->regs[r] ? old->regs[r] : join(e, old->regs[r], e->regs[r]), changed |= out->regs[r] != old->regs[r];
    out->cell = room(e, old->n), out->n = 0;
    for (i64 i = 0, j = 0; i < old->n; i++) {
        const Cell *a = &old->cell[i];
        while (j < e->cells && (e->stack[j].base < a->base || (e->stack[j].base == a->base && e->stack[j].key < a->key))) j++;
        V v = j < e->cells && e->stack[j].base == a->base && e->stack[j].key == a->key ? join(e, a->v, e->stack[j].v) : UNKNOWN;
        if (v != a->v) changed = 1;
        if (v) out->cell[out->n] = *a, out->cell[out->n++].v = v;
    }
    return changed;
}

/* 走到 index：每个块首最多留 4 个状态。合并会丢掉被调用者保存寄存器（x19–x28）里的已知值时不合并，分路径各跟各的
 * （编译器在不同路径上给 x19 装不同对象，硬合并后面的虚调用就全成"接收者未知"）。 */
static void arrive(Engine *e, i64 index) {
    if (index < 0) return;
    if (e->block_epoch[index] != e->run) {
        e->block_epoch[index] = e->run, e->block_of[index] = (i32)e->blocks.n;
        PUSH(e->blocks, Block, {.n = 1, .state = {keep(e)}});
        PUSH(e->todo, Todo, {index, 0});
        return;
    }
    Block *b = &AT(e->blocks, Block, e->block_of[index]);
    for (int i = 0; i < b->n; i++) {
        State s;
        if (!join_state(e, &b->state[i], &s)) return;
        int lost = 0;
        for (int r = 19; r < 29; r++) lost |= !s.regs[r] && (b->state[i].regs[r] || e->regs[r]);
        if (lost) continue;
        b->state[i] = s;
        PUSH(e->todo, Todo, {index, i});
        return;
    }
    if (b->n < 4) {
        b->state[b->n] = keep(e), b->visits[b->n] = 0;
        PUSH(e->todo, Todo, {index, b->n++});
        return;
    }
    State s;
    if (join_state(e, &b->state[0], &s)) { b->state[0] = s; PUSH(e->todo, Todo, {index, 0}); }
}

static void give_back(Engine *e, V v) {                                 /* ret */
    if (KIND(v) != K_O) v = UNKNOWN;
    V key = address(e, e->f);
    i64 pinned = got(&e->pinned_ret, key);
    if (!v && pinned >= 0) v = object(e, pinned, M);
    put(e, &e->rets, key, v);
}

static void run(Engine *e, i64 f) {
    explore(e, f);
    e->f = pc_of(e, f), e->run++, e->blocks.n = e->todo.n = 0, e->arena_block = 0;
    if (e->arena.n) AT(e->arena, List, 0).n = 0;
    entry_args(e, f, e->regs), e->cells = 0;
    arrive(e, f);
    while (e->todo.n) {
        Todo t = AT(e->todo, Todo, --e->todo.n);
        Block *b = &AT(e->blocks, Block, e->block_of[t.index]);
        if (b->visits[t.which] >= 24) continue;
        b->visits[t.which]++;
        const State *s = &b->state[t.which];
        memcpy(e->regs, s->regs, sizeof e->regs);
        if (s->n > e->stack_cap) e->stack_cap = s->n * 2, e->stack = realloc(e->stack, e->stack_cap * sizeof(Cell));
        memcpy(e->stack, s->cell, s->n * sizeof(Cell)), e->cells = s->n;
        for (i64 at = t.index; at >= 0;) {
            const Ins *d = &e->ins[at];
            u64 pc = pc_of(e, at);
            i64 next = index_of(e, pc + 4);
            if (d->op == B || d->op == BCOND || d->op == CBZ || d->op == TBZ) {
                i64 to = index_of(e, (u64)d->value);
                if (to >= 0 && e->entry[to] && to != f) {               /* 尾调用 */
                    edge(e, to, arguments(e), M);
                    give_back(e, cap(e, known(&e->prev_rets, address(e, (u64)d->value)), M));
                    to = -1;
                }
                arrive(e, to);
                if (d->op != B) arrive(e, next);
                break;
            }
            if (d->op == RETURN) { give_back(e, e->regs[0]); break; }
            if (d->op == STOP) break;
            if (d->op == BR) {
                i64 n;
                const u64 *to = jump_table(e, pc, &n);
                if (!n) call_through(e, pc, d->rn);
                for (i64 i = 0; i < n; i++) {
                    int again = 0;
                    for (i64 j = 0; j < i; j++) again |= to[j] == to[i];
                    i64 at2 = index_of(e, to[i]);
                    if (!again && at2 >= 0 && (!e->entry[at2] || at2 == f)) arrive(e, at2);
                }
                break;
            }
            step(e, at, pc);
            if (next >= 0 && e->entry[next] && next != f) break;        /* 落进下一个函数：前面多半是不返回的调用，不当尾调用 */
            if (next >= 0 && e->leader[next] == e->epoch) { arrive(e, next); break; }
            at = next;
        }
    }
}

/* ---------------------------------------------------------------- 给 Python 的接口 */

Engine *flow_new(const Ask *ask, const u64 *base, const u32 *const *w, const i64 *n, i64 chunks, const u64 *noreturn, i64 quiet, const i64 *callback, i64 osmeta) {
    Engine *e = calloc(1, sizeof *e);
    e->ask = *ask, e->chunks = chunks, e->callback = callback, e->osmeta = osmeta;
    e->chunk = malloc(chunks * sizeof(Chunk));
    for (i64 i = 0; i < chunks; i++) e->chunk[i] = (Chunk){base[i], w[i], n[i], e->count}, e->count += n[i];
    i64 all = e->count + 1;
    e->ins = malloc(all * sizeof(Ins));
    e->entry = calloc(all, 1), e->covered = calloc(all, 1), e->unknown_in = calloc(all, 1), e->escaped = calloc(all, 1);
    e->registered = calloc(all, 1), e->taken = calloc(all, 1), e->ctor = calloc(all, 1);
    e->leader = calloc(all, 4), e->seen = calloc(all, 4), e->block_epoch = calloc(all, 4), e->block_of = malloc(all * 4);
    for (i64 c = 0; c < chunks; c++)
        for (i64 i = 0; i < n[c]; i++) {
            Ins *d = &e->ins[e->chunk[c].first + i];
            *d = decode(w[c][i], base[c] + 4 * i);
            if (d->op == BL) for (i64 k = 0; k < quiet; k++) if ((u64)d->value == noreturn[k]) { *d = (Ins){.op = STOP}; break; }
        }
    e->vals = e->val_cap = 0;
    e->val = malloc((e->val_cap = 4096) * sizeof(Val));
    e->val[0] = (Val){0}, e->val[1] = (Val){.k = K_BOT}, e->vals = 2;
    return e;
}

/* rows：每行 [种类 0 不知道 1 没有来源 2 对象 3 成员地址, 类, 偏移, 把握] */
static V given(Engine *e, const i64 *row) { return row[0] < 2 ? (V)row[0] : row[0] == 2 ? object(e, row[1], row[3]) : make(e, K_I, row[1], row[2], 0, row[3]); }
void flow_seeds(Engine *e, const u64 *f, const i64 *rows, i64 n) {      /* f 升序 */
    for (i64 i = 0; i < n; i++) {
        Seed s = {.f = index_of(e, f[i])};
        for (int r = 0; r < 8; r++) s.args.regs[r] = given(e, rows + 4 * (8 * i + r));
        PUSH(e->seeds, Seed, s);
    }
}
void flow_pins(Engine *e, const u64 *f, const i64 *r, const i64 *rows, i64 n) { for (i64 i = 0; i < n; i++) PUSH(e->pins, Pin, {index_of(e, f[i]), r[i], given(e, rows + 4 * i)}); }

enum { MARK_ENTRY, MARK_UNKNOWN, MARK_TAKEN, MARK_REGISTERED };
void flow_mark(Engine *e, int which, const u64 *f, i64 n) {
    u8 *marks[] = {e->entry, e->unknown_in, e->taken, e->registered};
    for (i64 i = 0; i < n; i++) { i64 at = index_of(e, f[i]); if (at >= 0) marks[which][at] = 1; }
}

enum { AT_LOAD_SEED, AT_CALL_SEED, AT_LOAD_PIN, AT_RET_PIN, AT_PINNED_RET, AT_FIELD_SEED };
void flow_types(Engine *e, int which, const i64 *owner, const u64 *key, const i64 *cls, i64 n) {      /* 地址或 (owner, 偏移) → 类 */
    Table *tables[] = {&e->load_seeds, &e->call_seeds, &e->load_pins, &e->ret_pins, &e->pinned_ret, &e->field_seeds};
    for (i64 i = 0; i < n; i++) set(tables[which], owner ? field(e, owner[i], (i64)key[i]) : address(e, key[i]), (V)cls[i]);
}
void flow_sticky(Engine *e, i64 cls) { *map_at(&e->sticky, (u64)cls + 1, 1) = 1; }
void flow_ptmf(Engine *e, const u64 *f, i64 n) { for (i64 i = 0; i < n; i++) *map_at(&e->ptmf, f[i] + 1, 1) = 1; }

/* 每个键一串地址或偏移：键 → at[first[i]..first[i+1])。which 0：(类, 槽偏移) → 实现；1：函数 → 槽偏移 */
void flow_lists(Engine *e, int which, const i64 *cls, const u64 *key, const i64 *first, const u64 *at, i64 n) {
    for (i64 i = 0; i < n; i++) {
        List *l = which ? &e->new_slots : &e->vimpls;
        *map_at(which ? &e->new_slot : &e->vimpl, which ? (u64)index_of(e, key[i]) + 1 : (u64)(cls[i] + 1) << 32 | (u32)key[i], 1) = l->n;
        for (i64 k = first[i]; k < first[i + 1]; k++) PUSH(*l, i64, which ? (i64)at[k] : index_of(e, at[k]));
        PUSH(*l, i64, -1);
    }
}

static int same_map(const Map *a, Map *b) {
    if (a->count != b->count) return 0;
    for (i64 i = 0; i < a->cap; i++) if (a->key[i] && map_get(b, a->key[i]) < 0) return 0;
    return 1;
}
static int same_edges(Engine *e) {
    if (e->edges.n != e->prev_edges.n) return 0;
    for (i64 i = 0; i < e->edge_at.cap; i++) {
        if (!e->edge_at.key[i]) continue;
        i64 at = map_get(&e->prev_edge_at, e->edge_at.key[i]);
        if (at < 0 || memcmp(&AT(e->edges, Args, e->edge_at.value[i]), &AT(e->prev_edges, Args, at), sizeof(Args))) return 0;
    }
    return 1;
}
static void clear(Map *m) { if (m->cap) memset(m->key, 0, m->cap * 8); m->count = 0; }
#define SWAP(a, b) do { __typeof__(a) _t = a; a = b, b = _t; } while (0)
static void begin(Engine *e) { clear(&e->edge_at), e->edges.n = 0, empty(&e->rets), empty(&e->fields), empty(&e->globals); }

/* 函数间只传参数类型、返回类型、字段类型、全局变量类型，迭代到不变（最多 rounds 轮），再跑一轮记下每条指令看到了什么。 */
void flow_solve(Engine *e, int rounds) {
    for (int k = 0; k < rounds; k++) {
        begin(e), clear(&e->unknown_voffs);
        for (i64 f = 0; f < e->count; f++) if (e->entry[f]) run(e, f);
        int done = same_edges(e) && same_table(&e->rets, &e->prev_rets) && same_table(&e->fields, &e->prev_fields) &&
                   same_table(&e->globals, &e->prev_globals) && same_map(&e->unknown_voffs, &e->prev_unknown_voffs);
        SWAP(e->edges, e->prev_edges); SWAP(e->edge_at, e->prev_edge_at); SWAP(e->rets, e->prev_rets);
        SWAP(e->fields, e->prev_fields); SWAP(e->globals, e->prev_globals); SWAP(e->unknown_voffs, e->prev_unknown_voffs);
        if (done) break;
    }
    e->recording = 1;
    begin(e);
    memset(e->covered, 0, e->count);
    for (i64 f = 0; f < e->count; f++) if (e->entry[f]) run(e, f);
}
void flow_run(Engine *e, u64 f) { i64 at = index_of(e, f); if (at >= 0) run(e, at); }
int flow_covered(const Engine *e, u64 a) { i64 at = index_of(e, a); return at >= 0 && e->covered[at]; }
i64 flow_reach(const Engine *e, u64 *out) {                             /* 分析到了的指令 */
    i64 n = 0;
    for (i64 i = 0; i < e->count; i++) if (e->covered[i]) out[n++] = pc_of(e, i);
    return n;
}
i64 flow_this(Engine *e, u64 f) { V regs[32]; entry_args(e, index_of(e, f), regs); return regs[0]; }

typedef struct { i64 kind, conf, cls, lo, hi, b; } Row;
i64 flow_values(const Engine *e, i64 from, Row *out) {
    for (i64 i = from; out && i < e->vals; i++) { Val v = e->val[i]; out[i - from] = (Row){v.k, v.conf, v.cls, (i64)v.a, (i64)(v.a >> 64), v.b}; }
    return e->vals;
}
const void *flow_records(Engine *e, int which, i64 *n) {
    e->named.n = 0;
    for (i64 i = 0; which == 10 && i < e->nsrc.keys.n; i++) { V key = AT(e->nsrc.keys, V, i); PUSH(e->named, At, {(u64)VAL(key).a, got(&e->nsrc, key)}); }
    const List *lists[] = {&e->slot_sites, &e->field_sites, &e->field_spans, &e->reg_uses, &e->reg_sites, &e->bases, &e->ptmf_this, &e->calls, &e->indirect, &e->unknown_src, &e->named};
    *n = lists[which]->n;
    return lists[which]->at;
}

/* 每次访问：谁（对象是类，来历不明的指针是它的编号），哪个字段，在哪个函数、哪条指令。infer.Fields 用 */
typedef struct { i64 unknown, who, offset, width, f; u64 pc; } Access;
static i64 unknown_pointer(Engine *e, V v) {                            /* 只看从哪来，不看基址种类 */
    Val x = VAL(v);
    if (x.k == K_P && x.a >= 0) return make(e, K_P, 0, x.a, FROM_UNKNOWN, 0);
    return x.k == K_N || x.k == K_E ? v : -1;
}
i64 flow_accesses(Engine *e, Access *out, i64 *called, i64 *calls) {    /* out 至少是 bases 的两倍；called：经它虚调用过的来历不明的指针 */
    i64 n = 0, *start = malloc((e->count + 1) * 8), last = -1;
    Map loads = {0};
    for (i64 i = 0; i < e->count; i++) start[i] = last = e->entry[i] ? i : last;
    for (i64 i = 0; i < e->bases.n; i++) {
        At a = AT(e->bases, At, i);
        i64 at = index_of(e, a.pc);
        const Ins *d = &e->ins[at];
        Val v = VAL(a.v);
        if (d->op != MEM || d->form == INDEX || d->form == LITERAL || d->form == EXCLUSIVE || d->form == MULTI) continue;
        i64 offset = d->form == POST || d->form == PAIRPOST ? 0 : d->value, unknown = unknown_pointer(e, (V)a.v);
        if (v.k == K_A && v.a >= 0 && d->load && offset) *map_at(&loads, (u64)v.a, 1) = 1;
        if (!(v.k == K_O && offset) && unknown < 0) continue;
        for (int k = 0; k <= (d->form == PAIR || d->form == PAIRPRE || d->form == PAIRPOST); k++)
            out[n++] = (Access){unknown >= 0, unknown >= 0 ? unknown : v.cls, offset + k * d->size, d->size, start[at] >= 0 ? (i64)pc_of(e, start[at]) : 0, a.pc};
    }
    *calls = 0;
    for (i64 i = 0; i < e->bases.n; i++) {
        At a = AT(e->bases, At, i);
        i64 unknown = unknown_pointer(e, (V)a.v);
        if (unknown >= 0 && map_get(&loads, a.pc) >= 0) called[(*calls)++] = unknown;
    }
    map_free(&loads), free(start);
    return n;
}

void flow_free(Engine *e) {
    Map *maps[] = {&e->outside, &e->method, &e->vtable, &e->meta, &e->heap, &e->writable, &e->constant, &e->vimpl, &e->new_slot, &e->sets, &e->seen_records, &e->edge_at,
                   &e->prev_edge_at, &e->ptmf, &e->sticky, &e->unknown_voffs, &e->prev_unknown_voffs, &e->table};
    List *lists[] = {&e->outsides, &e->methods, &e->vimpls, &e->new_slots, &e->seeds, &e->pins, &e->members, &e->edges, &e->prev_edges, &e->slot_sites, &e->field_sites, &e->field_spans,
                     &e->reg_uses, &e->reg_sites, &e->bases, &e->ptmf_this, &e->calls, &e->indirect, &e->unknown_src, &e->named, &e->arena, &e->blocks, &e->todo, &e->walk};
    Table *tables[] = {&e->rets, &e->prev_rets, &e->fields, &e->prev_fields, &e->globals, &e->prev_globals, &e->nsrc, &e->ret_pins, &e->load_pins, &e->pinned_ret, &e->load_seeds, &e->call_seeds, &e->field_seeds};
    for (i64 i = 0; i < e->table.cap; i++) if (e->table.key[i]) free((void *)e->table.value[i]);
    for (i64 i = 0; i < e->members.n; i++) free(AT(e->members, List, i).at);
    for (i64 i = 0; i < e->arena.n; i++) free(AT(e->arena, List, i).at);
    for (size_t i = 0; i < sizeof maps / sizeof *maps; i++) map_free(maps[i]);
    for (size_t i = 0; i < sizeof lists / sizeof *lists; i++) free(lists[i]->at);
    for (size_t i = 0; i < sizeof tables / sizeof *tables; i++) free(tables[i]->at), free(tables[i]->keys.at);
    free(e->chunk), free(e->ins), free(e->entry), free(e->covered), free(e->unknown_in), free(e->escaped), free(e->registered), free(e->taken), free(e->ctor);
    free(e->leader), free(e->seen), free(e->block_epoch), free(e->block_of), free(e->val), free(e->hash), free(e->chain), free(e->stack), free(e);
}
