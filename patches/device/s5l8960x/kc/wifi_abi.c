/* 16、17 的用户态 IO80211 库 ↔ 搬过去的旧 IO80211Family：请求和事件的格式转换。依据见 docs/j72/15-17.md。
 * VERSION = 16 或 17；旧框架来自 12.5.8，挂点在 wifi_abi.py。 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;

struct request { char ifname[16]; u32 type, value, length, pad; u64 user; };
struct kev { u32 vendor, class, subclass, code; struct { u32 length; const void *data; } dv[5]; };
/* 处理函数的参数 */
#define ARGS void *ctl, void *iface, void *vif, struct request *req, int is64
#define PASS ctl, iface, vif, req, is64
enum { HANDLERS = 267, CAPABILITIES = 10 };
typedef int handler_t(ARGS);

/* 旧框架里的（只有声明，地址由挂点那边给） */
extern handler_t *const get_table[HANDLERS], *const set_table[HANDLERS];
extern int old_copyin(void *ctl, u64 user, void *kernel, u32 length);
extern int old_copyout(void *ctl, const void *kernel, u64 user, u32 length);
extern int old_post(struct kev *event, void *iface);
extern void *IOMalloc(u64 size);
extern void IOFree(void *p, u64 size);
extern void bzero(void *p, u64 size);
extern void *memmove(void *to, const void *from, u64 size);
/* 苹果的可变参数全在栈上：补满 8 个寄存器参数，后面的就落到栈上 */
extern void IOLog(const char *format, long, long, long, long, long, long, long, long, ...);

enum { INVALID = 22, NO_MEMORY = 12, UNSUPPORTED = 0x66 };
enum { SCAN = VERSION == 16 ? 0x1550 : 0x1590, RESULT = VERSION == 16 ? 0x48c : 0x4cc, ASSOCIATE = VERSION == 16 ? 0x250 : 0x358 };
enum { OLD_SCAN = 0x9d4, OLD_RESULT = 0x98, IE = 0x8c, IE_MAX = 0x400 };

enum action {
    AS_IS,      /* 长度核对后照原样交下去，copyin 处另有转换 */
    CUT,        /* 新的只在尾部加了字段：按旧长度交下去，多出的填零 */
    STATE,      /* 旧的放在 value 里返回，新的要写进用户缓冲 {版本, 值} */
    SERVICE,    /* AWDL 服务：新的变长，内容接在 length 字节的头后面，下限和总长在 request 里查 → service_in */
    REFUSE,     /* 长度变了、字段没核对，旧框架自己又不查长度 */
};
static const struct rule { u16 type; u8 set, action; u16 length, old; } rules[] = {
    { 2, 0, CUT, 16, 12 },                                  /* 认证方式：+0xc 是新加的 AUTH_UPPER_EXT */
    { 2, 1, CUT, 16, 12 },
    { 10, 1, AS_IS, SCAN, SCAN },                           /* 扫描请求 → scan_in */
    { 11, 0, AS_IS, RESULT, OLD_RESULT },                   /* 扫描结果 → result_in、result_out */
    { 12, 0, CUT, VERSION == 16 ? 13 : 16, CAPABILITIES },  /* 网卡能力位图 */
    { 20, 1, AS_IS, ASSOCIATE, ASSOCIATE },                 /* 关联 → associate_in */
    { 27, 0, CUT, 4824, 0x608 },                            /* 支持的信道：{版本, 个数, 每项 12 字节}，旧 128 项、新 400 项；旧的末尾 16 字节不要 */
    { 254, 0, CUT, 4824, 0x608 },
    { 103, 0, AS_IS, RESULT, OLD_RESULT },                  /* 当前网络：结构和扫描结果一样 */
    { 337, 0, CUT, 36, 32 },                                /* 信号质量上报的配置：第 8 个 CCA 分界是新加的 */
    { 337, 1, CUT, 36, 32 },
    { 120, 1, SERVICE, 0x14, 0x20 },                        /* AWDL 发现、广播服务 */
    { 134, 0, CUT, 0x18, 0x14 },                            /* AWDL 同步状态：尾部多一个标志；写没人用，不转 */
    { 164, 0, CUT, 0xb8, 0xb4 },                            /* AirDrop 对端流量登记：尾部多一个 u16，wifip2pd 填 0 */
    { 164, 1, CUT, 0xb8, 0xb4 },
    { 24, 1, REFUSE }, { 25, 1, REFUSE }, { 346, 0, REFUSE },
#if VERSION == 17
    { 13, 0, STATE, 8, 0 },
    { 47, 1, REFUSE },
#endif
};

static void report(const struct request *req, int set, u32 length, int error)
{
    static u8 seen[2][355];                                 /* 每个编号只打一次 */
    u32 i = req->type - 1 < 354 ? req->type : 0;
    if (seen[set][i])
        return;
    seen[set][i] = 1;
    IOLog("IO80211 ABI: %s %d, length %d: refused (0x%x)\n", 0, 0, 0, 0, 0, 0, 0, (long)(set ? "set" : "get"), (long)req->type, (long)length, (long)(u32)error);
}

static int request(ARGS, int set)
{
    handler_t *handler = (set ? set_table : get_table)[req->type - 1];      /* 分发处已经查过上界和空项 */
    const struct rule *rule = 0;
    u32 length = req->length;
    for (u32 i = 0; i < sizeof(rules) / sizeof(rules[0]); i++)
        if (rules[i].type == req->type && rules[i].set == set)
            rule = &rules[i];
    if (!rule) {
        int error = handler(PASS);
        if (error == INVALID || error == UNSUPPORTED)
            report(req, set, length, error);
        return error;
    }
    int fits = length == rule->length;
    if (rule->action == SERVICE && length >= rule->length && req->user) {
        u16 content;
        int error = old_copyin(ctl, req->user + 0x10, &content, sizeof(content));
        if (error)
            return error;
        fits = length == rule->length + content;
    }
    if (rule->action == REFUSE || !fits || !req->user || !is64) {
        report(req, set, length, INVALID);
        return INVALID;
    }
    req->length = rule->old;
    int error = handler(PASS);
    req->length = length;
    if (error || set)
        return error;
    if (rule->action == STATE) {
        u32 state[2] = { 1, req->value };
        return old_copyout(ctl, state, req->user, sizeof(state));
    }
    if (rule->action == CUT) {
        u32 more = length - rule->old;
        void *zero = IOMalloc(more);
        if (!zero)
            return NO_MEMORY;
        bzero(zero, more);
        error = old_copyout(ctl, zero, req->user + rule->old, more);
        IOFree(zero, more);
    }
    return error;
}

int wifi_get(ARGS)
{
    return request(PASS, 0);
}

int wifi_set(ARGS)
{
    return request(PASS, 1);
}

/* 扫描请求：前 0x48 字节相同，后面是信道、标志、RSSI 门限、网络名 */
struct channel { u32 version, number, flags; };
struct name { u32 version, length; u8 rest[0x30]; };
struct head { u32 version, bss; u8 bssid[8]; u32 ssid_length; u8 ssid[32]; u32 mode, phy; u16 dwell, pad; u32 rest, channels; };
struct old_scan { struct head head; struct channel channel[128]; u32 flags, rssi, names; struct name name[16]; };
struct new_scan { struct head head; struct channel channel[400]; u64 flags; u32 rssi, names; struct name name[10]; u32 short_ssid; };
_Static_assert(sizeof(struct head) == 0x48 && sizeof(struct old_scan) == OLD_SCAN, "旧扫描请求");
_Static_assert(__builtin_offsetof(struct new_scan, short_ssid) == 0x1548 && sizeof(struct new_scan) == 0x1550, "新扫描请求");
enum { CHANNEL_6GHZ = 0x2000, KNOWN_SCAN_FLAGS = 0xf };

static int convert_scan(const struct new_scan *in, struct old_scan *out)
{
    if (in->head.channels > 400 || in->names > 10 || in->head.ssid_length > 32)
        return INVALID;
    bzero(out, sizeof(*out));
    memmove(&out->head, &in->head, sizeof(out->head));
    out->head.version = 1;
    if (in->short_ssid) {                                   /* 6GHz 的短网络名：旧的没有，名字本来就是空的，按不指定名字扫 */
        out->head.ssid_length = 0;
        bzero(out->head.ssid, sizeof(out->head.ssid));
    }
    u32 n = 0;
    for (u32 i = 0; i < in->head.channels; i++) {
        if (in->channel[i].flags & CHANNEL_6GHZ)
            continue;
        if (n == 128)
            return INVALID;
        memmove(&out->channel[n++], &in->channel[i], sizeof(struct channel));
    }
    if (in->head.channels && !n)                            /* 0 个信道的意思是全扫，不能让它变成全扫 */
        return INVALID;
    out->head.channels = n;
    out->flags = (u32)in->flags & KNOWN_SCAN_FLAGS;
    out->rssi = in->rssi;
    out->names = in->names;
    for (u32 i = 0; i < in->names; i++) {
        if (in->name[i].length > 32)
            return INVALID;
        memmove(&out->name[i], &in->name[i], sizeof(struct name));
    }
    return 0;
}

int scan_in(void *ctl, u64 user, void *kernel, u32 length)
{
    struct new_scan *in = IOMalloc(sizeof(*in));
    if (!in)
        return NO_MEMORY;
    int error = old_copyin(ctl, user, in, sizeof(*in));     /* 17 在后面多 64 字节进程名，不用 */
    if (!error)
        error = convert_scan(in, kernel);
    IOFree(in, sizeof(*in));
    return error;
}

/* 扫描结果：前 0x8c 字节相同；IE 旧的由 +0x90 的指针给，新的直接接在 +0x8c，+0x8a 是调用者给的容量。17 在 +0x48c 还有调用者填的进程名，不动它 */
int result_in(void *ctl, u64 user, u8 *kernel, u32 length)
{
    int error = old_copyin(ctl, user, kernel, IE);
    if (error)
        return error;
    u16 *room = (u16 *)(kernel + 0x8a);
    if (*room > IE_MAX)
        *room = IE_MAX;
    *(u64 *)(kernel + 0x90) = user + IE;
    return 0;
}

int result_out(void *ctl, u8 *kernel, u64 user, u32 length)
{
    kernel[0x88] &= 1;                                      /* 旧的只有位 0（来自探测响应） */
    return old_copyout(ctl, kernel, user, IE);
}

/* 关联：16 只在尾部加字段；17 还把关联原因从 +0x1d1 挪到 +0x1d2，+0x1d1 成了标志的第三个字节 */
int associate_in(void *ctl, u64 user, u8 *kernel, u32 length)
{
    int error = old_copyin(ctl, user, kernel, length);
#if VERSION == 17
    if (!error) {
        kernel[0x1d1] = kernel[0x1d2];
        kernel[0x1d2] = 0;
    }
#endif
    return error;
}

/* AWDL 服务：前 0x12 字节相同；内容旧的由 +0x18 的用户地址给，新的直接接在 +0x14。内容格式一样 */
int service_in(void *ctl, u64 user, u8 *kernel, u32 length)
{
    bzero(kernel, length);
    int error = old_copyin(ctl, user, kernel, 0x12);
    if (!error && *(u16 *)(kernel + 0x10))
        *(u64 *)(kernel + 0x18) = user + 0x14;
    return error;
}

/* 旧处理函数会把 0x20 字节写回去，会盖掉内容 */
int service_out(void *ctl, const u8 *kernel, u64 user, u32 length)
{
    return 0;
}

enum { LINK_QUALITY = 0x27 };

/* 事件：数据短于用户态期望的长度就整条丢掉（9 是不查长度直接往后读），补零到新长度 */
int wifi_post(struct kev *event, void *iface)
{
    static const struct { u32 code, length; } grown[] = {
        { 4, 0x20 },                                        /* 链路变化：旧 0x1c，+0x1c、+0x1d 是新加的去抖状态 */
        { 9, 0x98 },                                        /* 关联完成：结果由用户态再发编号 21 取 */
        { 0x4c, VERSION == 16 ? 0x24 : 0x28 },              /* 四次握手：旧 8 = {状态, 原因} */
        { LINK_QUALITY, VERSION == 16 ? 0xb4 : 0xb8 },      /* 信号质量：旧 0xa0，尾部多 CCA 统计等，每段自带有效标志 */
    };
    u64 data[0xb8 / 8];
    for (u32 i = 0; i < sizeof(grown) / sizeof(grown[0]); i++)
        if (event->code == grown[i].code && event->dv[1].length < grown[i].length) {
            bzero(data, sizeof(data));
            if (event->dv[1].length)
                memmove(data, event->dv[1].data, event->dv[1].length);
            if (event->code == LINK_QUALITY)                /* QBSS 段的有效标志从 +0x4c 挪到 +0x50（旧的终端数），内部也变了，不给 */
                ((u8 *)data)[0x50] = 0;
            event->dv[1].length = grown[i].length;
            event->dv[1].data = data;
        }
    return old_post(event, iface);
}
