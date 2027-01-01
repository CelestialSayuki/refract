// 给不认 FSIOC_FIRMLINK_CTL 的旧 APFS（iOS 12 的 ramdisk）设 firmlink，由 refract-firmlinks.c 引入。
//
// firmlink 在盘上就是目录 inode 的 SF_FIRMLINK 标志，加一条 com.apple.fs.firmlink 内嵌属性（目标路径，带结尾 NUL）。内核不让写这个属性名，
// 离线往 B 树里插记录又要自己分裂节点、分配块。所以分两步：
//   --mark：卷挂着时，用 setxattr 写一条同样长、名字不受限的占位属性，记录由苹果的驱动插；
//   --raw ：容器里的卷全卸下后，直接在原始设备上把占位名换成真名（上层节点里的键也换），再给这些 inode 打标志，重算校验和。
// 两步都只改原有字节，不增删记录、不动空间分配。先把要改的块全部算好、核对完才开始写，写后读回；写坏了用原内容写回。
// 中途断开可以重跑：真名、占位名都认，标志补齐。
#include <stdint.h>
#include <stdlib.h>

#define APFS_BS 4096
#define MARK "com.apple.fs-firmlink"                     // 排序上紧挨着真名，换名不会越过别的属性
#define REAL "com.apple.fs.firmlink"
_Static_assert(sizeof MARK == sizeof REAL, "占位名要和真名一样长");
enum { REC_INODE = 3, REC_XATTR = 4 };
enum { NODE_ROOT = 1, NODE_LEAF = 2, NODE_FIXED = 4 };

struct place { uint64_t oid, xid, at; uint32_t flags; };
struct edit { uint64_t at; uint8_t old[APFS_BS], new[APFS_BS]; };
static int raw_fd;
static struct place *places;
static size_t place_count, edit_count, mark_count, flag_count;
static struct edit *edits;
static uint64_t *owners;                                  // 带 firmlink 属性的 inode
static size_t owner_count;

static uint16_t u16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint64_t u64(const uint8_t *p) { uint64_t v; memcpy(&v, p, 8); return v; }

static void stop(const char *what, uint64_t where) {
    fprintf(stderr, "%s（%#llx），没有改动\n", what, (unsigned long long)where);
    exit(1);
}

static void *grow(void *list, size_t count, size_t size) {       // 个数到 2 的幂就翻倍
    if (count & (count - 1)) return list;
    if (!(list = realloc(list, (count ? count * 2 : 1) * size))) stop("内存不够", count);
    return list;
}

static uint64_t fletcher(const uint8_t *block) {
    uint64_t a = 0, b = 0, m = 0xFFFFFFFF;
    for (int i = 8; i < APFS_BS; i += 4) { a = (a + u32(block + i)) % m; b = (b + a) % m; }
    uint64_t low = m - (a + b) % m;
    return (m - (a + low) % m) << 32 | low;
}

static int valid(const uint8_t *block) { return u64(block) == fletcher(block); }

static void load(uint64_t at, uint8_t *block) {
    for (size_t i = 0; i < edit_count; i++) if (edits[i].at == at) { memcpy(block, edits[i].new, APFS_BS); return; }
    if (at > INT64_MAX / APFS_BS || pread(raw_fd, block, APFS_BS, at * APFS_BS) != APFS_BS) stop("读不到块", at);
}

static void load_object(uint64_t at, uint8_t *block) {
    load(at, block);
    if (!valid(block)) stop("块的校验和不对", at);
}

static void change(uint64_t at, uint8_t *block) {
    uint64_t sum = fletcher(block);
    memcpy(block, &sum, 8);
    struct edit *e = NULL;
    for (size_t i = 0; i < edit_count; i++) if (edits[i].at == at) e = &edits[i];
    if (!e) {
        edits = grow(edits, edit_count, sizeof *edits);
        e = &edits[edit_count++];
        e->at = at;
        if (pread(raw_fd, e->old, APFS_BS, at * APFS_BS) != APFS_BS) stop("读不到块", at);
    }
    memcpy(e->new, block, APFS_BS);
}

struct record { uint8_t *key, *value; uint32_t key_size, value_size; };

// 取节点里第 i 条；越界就停。ghost（没有值）返回 0
static int record(uint8_t *node, uint64_t at, uint32_t i, struct record *r) {
    uint16_t flags = u16(node + 32);
    uint32_t table = 56 + u16(node + 40), keys = table + u16(node + 42), end = APFS_BS - (flags & NODE_ROOT ? 40 : 0);
    uint32_t wide = flags & NODE_FIXED ? 4 : 8;
    if (keys > end || table + (i + 1) * wide > keys) stop("节点目录越界", at);
    uint8_t *t = node + table + i * wide;
    uint32_t k = u16(t), v = u16(t + (wide == 4 ? 2 : 4));
    r->key_size = wide == 4 ? 16 : u16(t + 2);            // 定长的只有对象表：键 16，值 16（叶）或 8
    r->value_size = wide == 4 ? (flags & NODE_LEAF ? 16 : 8) : u16(t + 6);
    if (v == 0xFFFF) return 0;
    if (r->key_size < 8 || keys + k + r->key_size > end || v > end - keys || v < r->value_size) stop("节点记录越界", at);
    r->key = node + keys + k;
    r->value = node + end - v;
    return 1;
}

static int by_oid(const void *a, const void *b) {
    const struct place *x = a, *y = b;
    return x->oid != y->oid ? (x->oid < y->oid ? -1 : 1) : x->xid < y->xid ? -1 : x->xid > y->xid;
}

static void read_omap(uint64_t at, uint64_t limit, int depth) {
    uint8_t node[APFS_BS];
    struct record r;
    load_object(at, node);
    if (depth > 12 || !(u16(node + 32) & NODE_FIXED)) stop("对象表的格式不认识", at);
    for (uint32_t i = 0; i < u32(node + 36); i++) {
        if (!record(node, at, i, &r)) continue;
        if (!(u16(node + 32) & NODE_LEAF)) { read_omap(u64(r.value), limit, depth + 1); continue; }
        if (u64(r.key + 8) > limit) continue;
        places = grow(places, place_count, sizeof *places);
        places[place_count++] = (struct place){u64(r.key), u64(r.key + 8), u64(r.value + 8), u32(r.value)};
    }
}

static void open_omap(uint64_t omap, uint64_t limit) {
    uint8_t block[APFS_BS];
    place_count = 0;
    load_object(omap, block);
    read_omap(u64(block + 0x30), limit, 0);
    qsort(places, place_count, sizeof *places, by_oid);
}

static uint64_t find(uint64_t oid) {                      // 同一对象取事务号最大的
    size_t low = 0, high = place_count;
    while (low < high) { size_t mid = (low + high) / 2; if (places[mid].oid <= oid) low = mid + 1; else high = mid; }
    if (!low || places[low - 1].oid != oid || places[low - 1].flags & 1) stop("对象表里没有", oid);
    if (places[low - 1].flags & ~2u) stop("节点是加密的或格式不认识", oid);
    return places[low - 1].at;
}

static uint64_t owner_of(const uint8_t *key) { return u64(key) & 0x0FFFFFFFFFFFFFFF; }
static int type_of(const uint8_t *key) { return key[7] >> 4; }

// 0 不是；1 占位名；2 真名
static int firmlink_key(const struct record *r) {
    if (type_of(r->key) != REC_XATTR || r->key_size != 10 + sizeof REAL || u16(r->key + 8) != sizeof REAL) return 0;
    return !memcmp(r->key + 10, MARK, sizeof MARK) ? 1 : !memcmp(r->key + 10, REAL, sizeof REAL) ? 2 : 0;
}

static int owned(uint64_t from, uint64_t to) {            // [from, to] 里有没有要打标志的
    for (size_t i = 0; i < owner_count; i++) if (owners[i] >= from && owners[i] <= to) return 1;
    return 0;
}

// 第一遍（flags = 0）：全树找 firmlink 属性，占位名换成真名。第二遍：只走到那些 inode，打标志。
static void walk(uint64_t oid, int flags, int depth) {
    uint64_t at = find(oid);
    uint8_t node[APFS_BS];
    struct record r, next;
    load_object(at, node);
    if (depth > 12 || u64(node + 8) != oid || u16(node + 32) & ~(NODE_ROOT | NODE_LEAF)) stop("目录树的节点不认识", at);
    int leaf = u16(node + 32) & NODE_LEAF, changed = 0;
    uint32_t count = u32(node + 36);
    for (uint32_t i = 0; i < count; i++) {
        if (!record(node, at, i, &r)) stop("目录树里有没有值的记录", at);
        int more = i + 1 < count && record(node, at, i + 1, &next);
        int kind = firmlink_key(&r);
        // 名字夹在占位名和真名中间的属性：换名会打乱顺序，停下不猜
        if (type_of(r.key) == REC_XATTR && !kind && r.key_size > 10 && r.key[r.key_size - 1] == 0 &&
            strcmp((char *)r.key + 10, MARK) > 0 && strcmp((char *)r.key + 10, REAL) < 0) stop("属性名夹在中间", owner_of(r.key));
        if (!flags && kind == 1) {
            memcpy(r.key + 10, REAL, sizeof REAL);
            changed = 1;
        }
        if (!leaf) {
            if (r.value_size != 8) stop("上层节点的值不认识", at);
            if (!flags || owned(owner_of(r.key), more ? owner_of(next.key) : UINT64_MAX)) walk(u64(r.value), flags, depth + 1);
        } else if (!flags && kind) {
            if (owner_count && owners[owner_count - 1] == owner_of(r.key)) stop("目录上真名、占位名都有", owner_of(r.key));
            if (r.value_size < 6 || u16(r.value) != 2 || u16(r.value + 2) + 4u != r.value_size || r.value[r.value_size - 1]) stop("firmlink 属性的内容不对", at);
            owners = grow(owners, owner_count, sizeof *owners);
            owners[owner_count++] = owner_of(r.key);
            mark_count += kind == 1;
        } else if (flags && type_of(r.key) == REC_INODE && owned(owner_of(r.key), owner_of(r.key))) {
            if (r.value_size < 92 || (u16(r.value + 80) & S_IFMT) != S_IFDIR) stop("带 firmlink 属性的不是目录", owner_of(r.key));
            uint32_t bsd = u32(r.value + 68) | SF_FIRMLINK;
            changed |= bsd != u32(r.value + 68);
            memcpy(r.value + 68, &bsd, 4);
            flag_count++;
        }
    }
    if (changed) change(at, node);
}

static int raw(const char *device, int index) {
    uint8_t super[APFS_BS], block[APFS_BS], volume[APFS_BS];
    if ((raw_fd = open(device, O_RDWR)) < 0) { perror(device); return 1; }          // 还有卷挂着会报 Resource busy
    load(0, super);
    if (memcmp(super + 32, "NXSB", 4) || u32(super + 0x24) != APFS_BS || u32(super + 0x68) >> 31) stop("不是认识的 APFS 容器", 0);
    uint64_t base = u64(super + 0x70), ring = u32(super + 0x68);
    int found = 0;
    for (uint64_t i = 0; i < ring; i++) {
        load(base + i, block);
        if (!memcmp(block + 32, "NXSB", 4) && valid(block) && (!found || u64(block + 16) > u64(super + 16))) { memcpy(super, block, APFS_BS); found = 1; }
    }
    if (!found || index < 1 || (uint32_t)index > u32(super + 0xB4) || u32(super + 0xB4) > 100) stop("容器里没有这个卷", index);
    open_omap(u64(super + 0xA0), u64(super + 16));
    uint64_t at = find(u64(super + 0xB8 + 8 * (index - 1)));
    load_object(at, volume);
    if (memcmp(volume + 32, "APSB", 4)) stop("不是卷超级块", at);
    if (!(u64(volume + 0x108) & 1) || u64(volume + 0x38) & 0x20 || u64(volume + 0xD8)) stop("卷是加密的、封了印或有快照", index);
    open_omap(u64(volume + 0x80), u64(volume + 16));
    uint64_t root = u64(volume + 0x88);
    walk(root, 0, 0);
    if (!owner_count) stop("没有标记过的目录，先跑 --mark", index);
    walk(root, 1, 0);
    if (flag_count != owner_count) stop("有目录的 inode 没找到", flag_count);
    size_t done = 0;
    for (; done < edit_count; done++) {
        struct edit *e = &edits[done];
        if (pwrite(raw_fd, e->new, APFS_BS, e->at * APFS_BS) != APFS_BS || pread(raw_fd, block, APFS_BS, e->at * APFS_BS) != APFS_BS ||
            memcmp(block, e->new, APFS_BS)) break;
    }
    if (done < edit_count) {
        int bad = 0;
        perror(device);
        for (size_t i = 0; i <= done; i++) bad |= pwrite(raw_fd, edits[i].old, APFS_BS, edits[i].at * APFS_BS) != APFS_BS;
        fprintf(stderr, bad ? "写失败，也没能全部写回\n" : "写失败，已写回原内容\n");
        return 1;
    }
    sync();
    close(raw_fd);
    printf("firmlinks: %zu set, 0 failed（改了 %zu 块，新标记 %zu 个）\n", owner_count, edit_count, mark_count);
    return 0;
}
