// iOS 16.7.16 (20H392) locationd 的 M8 传输层。地址为未滑动的 VA。
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <stdlib.h>
#include <dispatch/dispatch.h>
#include <os/log.h>
#include <os/lock.h>
#include <mach-o/dyld.h>
#include <mach/mach.h>
#include <CoreFoundation/CoreFoundation.h>

typedef mach_port_t io_object_t, io_service_t, io_connect_t;
typedef struct IONotificationPort *IONotificationPortRef;
typedef void *IOHIDEventRef;
enum { kIOMasterPortDefault = 0 };
CFMutableDictionaryRef IOServiceMatching(const char *);
io_service_t IOServiceGetMatchingService(mach_port_t, CFDictionaryRef);
kern_return_t IOServiceOpen(io_service_t, task_port_t, uint32_t, io_connect_t *);
kern_return_t IOServiceClose(io_connect_t);
kern_return_t IOObjectRelease(io_object_t);
kern_return_t IOConnectCallStructMethod(io_connect_t, uint32_t, const void *, size_t, void *, size_t *);
IONotificationPortRef IONotificationPortCreate(mach_port_t);
void IONotificationPortDestroy(IONotificationPortRef);
CFRunLoopSourceRef IONotificationPortGetRunLoopSource(IONotificationPortRef);
kern_return_t IOServiceAddInterestNotification(IONotificationPortRef, io_service_t, const char *,
    void (*)(void *, io_service_t, uint32_t, void *), void *, io_object_t *);
void IOHIDEventGetVendorDefinedData(IOHIDEventRef, uint8_t **, long *);
uint64_t IOHIDEventGetTimeStamp(IOHIDEventRef);
void *_Znwm(size_t);
void _ZdlPv(void *);

// 默认是 16.7.16；-DLOCATIOND17 是 17.7.12 (21H472) 的 locationd：同一份传输层，
// 只换地址、基类字段偏移、虚表槽号、配置和气压包里 17 插入的字节。
#ifdef LOCATIOND17
#define FACTORY_SLOT 0x102388670          // system/ios17/rootfs/motion.py 在 __bss 末尾预留
#else
#define FACTORY_SLOT 0x101cefde8          // motion.py 在 __bss 末尾预留
#endif
// -DM7：A7 的 M7（12.5.8 固件），几种包比 15 的 M8 短，长度不符会整包丢掉。换算同 device/s5l8960x/rootfs/motion_replies.S 的 IOS15。
static uintptr_t S;                      // slide
#define A(va) ((void *)(S + (va)))
#define FN(t, va) ((t)A(va))
#define U8(p, o) (*(uint8_t *)((char *)(p) + (o)))
#define U32(p, o) (*(uint32_t *)((char *)(p) + (o)))
#define U64(p, o) (*(uint64_t *)((char *)(p) + (o)))
#define D(p, o) (*(double *)((char *)(p) + (o)))
#define PTR(p, o) (*(void **)((char *)(p) + (o)))

static uint16_t read16(const uint8_t *p, size_t offset) {
    uint16_t value;
    memcpy(&value, p + offset, sizeof value);
    return value;
}

static uint32_t read32(const uint8_t *p, size_t offset) {
    uint32_t value;
    memcpy(&value, p + offset, sizeof value);
    return value;
}

static uint64_t read64(const uint8_t *p, size_t offset) {
    uint64_t value;
    memcpy(&value, p + offset, sizeof value);
    return value;
}

static os_log_t L;

// locationd 的两个 C++ 函数将 shared_ptr 通过 ARM64 的间接返回寄存器 x8 写出。
typedef struct { void *object, *control; } SharedPtr;
__attribute__((naked, noinline))
static void call_shared(void *target, SharedPtr *out, void *self, const void *arg) {
    __asm__("mov x16, x0\n"
            "mov x8, x1\n"
            "mov x0, x2\n"
            "mov x1, x3\n"
            "br x16");
}

// ---- locationd 内部函数（未滑动 VA）和随版本变的布局 ----
#ifdef LOCATIOND17
#define VA_BASE_CTOR        0x1010c3b04
#define VA_BASE_DTOR        0x1010c5474
#define VA_SET_FEATURES     0x1010c0cc4
#define VA_FINISH_CONFIG    0x1010c1900
#define VA_MACH_TO_WALL     0x10016fe08
#define VA_UPDATE_WALL      0x1010c0548
#define VA_NOTIFY           0x10015aa80
#define VA_NOTIFY_BUFFERED  0x100136c10
#define VA_ON_COPROC        0x1001362e8
#define VA_CAPS             0x1001ce168
#define VA_CAPS2            0x1001fe5f8
#define VA_OSCAR_ACTIVITY   0x1010c0c74
#define VA_SILO             0x1001364f8
#define VA_SILO_ASYNC       0x1000ab74c
#define VA_SILO_SYNC        0x1000ab000
#define VA_SILO_RUNLOOP     0x1001c3fd4
#define VA_HID_MGR          0x100acfd64
#define VA_MACH_TO_CF       0x10013622c
#define VA_SHARED_MOVE      0x1008b3078
#define VA_SET_DRIVER       0x100622190
#define VA_HID_CALLBACK     0x100ad2298
#define VA_RESET_ACTIVITY   0x1010c0928
#define VA_DEFAULTS         0x100086b90
#define VA_READ_BYTE        0x1001fe278
#define VA_READ_DICT        0x10057b0fc
#define VA_READ_INT         0x1001fe588
#define VA_HID_OPEN         0x101990dcc
#define VA_GROUP            0x10221d650
#define PRIMARY_SIZE    0x6d8    // visitor 虚表在主虚表里的位置
#define VISITOR_SLOTS   81
#define SEC_OFFSETS     0x3b0,0x3f8,0x430,0x458,0x4a8,0x4e0,0x520,0x558,0x588,0x5d0,0x5f8,0x660,0x688,0x6b0
#define SLOT_COUNTS_STEPS 24     // 计步是否启用
#define SLOT_CONFIGURE  68
#define SLOT_CONFIGURE_H 69
#define SLOT_STARTSTOP  71
#define SLOT_HELLO      116
#define NOTE_SLOTS      0x34
#define STEPV 0x1a8
#define ELEVV 0x1c0
#define ACTV 0x190
#define ACTBYTE 0x240
#define NOBUF 0x28c
#else
#define VA_BASE_CTOR        0x100ba3d70
#define VA_BASE_DTOR        0x100ba5430
#define VA_SET_FEATURES     0x100ba1b54
#define VA_FINISH_CONFIG    0x100ba251c
#define VA_MACH_TO_WALL     0x100ba0f00
#define VA_UPDATE_WALL      0x100ba0cbc
#define VA_NOTIFY           0x10066fdec
#define VA_NOTIFY_BUFFERED  0x100ba10cc
#define VA_ON_COPROC        0x100bb01b8
#define VA_CAPS             0x1003b5670
#define VA_CAPS2            0x1003b6180
#define VA_OSCAR_ACTIVITY   0x100ba1b08
#define VA_SILO             0x100683d7c
#define VA_SILO_ASYNC       0x100683f04
#define VA_SILO_SYNC        0x100683e4c
#define VA_SILO_RUNLOOP     0x100684048
#define VA_HID_MGR          0x1006b2110
#define VA_MACH_TO_CF       0x1010f959c
#define VA_SHARED_MOVE      0x1004aa9a8
#define VA_SET_DRIVER       0x10025a064
#define VA_HID_CALLBACK     0x1006b558c
#define VA_RESET_ACTIVITY   0x100ba0fac
#define VA_DEFAULTS         0x1006844ec
#define VA_READ_BYTE        0x1001bf298
#define VA_READ_DICT        0x1001bf48c
#define VA_READ_INT         0x1001bfc7c
#define VA_HID_OPEN         0x101316a34
#define VA_GROUP            0x101ba4b20
#define PRIMARY_SIZE    0x6a8
#define VISITOR_SLOTS   73
#define SEC_OFFSETS     0x398,0x3d8,0x410,0x438,0x488,0x4c0,0x500,0x538,0x568,0x5b0,0x5d8,0x630,0x658,0x680
#define SLOT_COUNTS_STEPS 23
#define SLOT_CONFIGURE  64
#define SLOT_CONFIGURE_H 65
#define SLOT_STARTSTOP  67
#define SLOT_HELLO      113
#define NOTE_SLOTS      0x30     // 16 的 CLSPU 基类使用 48 个通知槽，包含编号 47
#define STEPV 0x198              // vector<0xa0>
#define ELEVV 0x1b0              // vector<0x40>
#define ACTV 0x180               // vector<0xa8>
#define ACTBYTE 0x230            // 15 +0x1e8
#define NOBUF 0x27c
#endif
#define base_ctor(o, n, i, f)  FN(void *(*)(void *, const char *, int, int), VA_BASE_CTOR)(o, n, i, f)
#define base_dtor(o)           FN(void (*)(void *), VA_BASE_DTOR)(o)
#define set_features(o, f, b)  FN(void (*)(void *, uint32_t, int), VA_SET_FEATURES)(o, f, b)
#define finish_config(o)       FN(void (*)(void *), VA_FINISH_CONFIG)(o)
#define mach_to_wall(o, t)     FN(double (*)(void *, double), VA_MACH_TO_WALL)(o, t)
#define update_wall(o)         FN(void (*)(void *), VA_UPDATE_WALL)(o)
#define notify(o, n, d, l)     FN(void (*)(void *, int, const void *, size_t), VA_NOTIFY)(o, n, d, l)
#define notify_buffered(o)     FN(void (*)(void *), VA_NOTIFY_BUFFERED)(o)
#define on_coproc(o, d, l, t)  FN(void (*)(void *, const uint8_t *, size_t, const double *), VA_ON_COPROC)(o, d, l, t)
#define caps()                 FN(uint64_t (*)(void), VA_CAPS)()
#define caps2()                FN(uint64_t (*)(void), VA_CAPS2)()
#define oscar_activity()       FN(uint8_t (*)(void), VA_OSCAR_ACTIVITY)()
#define silo()                 FN(void *(*)(void), VA_SILO)()
#define silo_async(s, b)       FN(void (*)(void *, void (^)(void)), VA_SILO_ASYNC)(s, b)
#define silo_sync(s, b)        FN(void (*)(void *, void (^)(void)), VA_SILO_SYNC)(s, b)
#define silo_runloop(s)        FN(CFRunLoopRef (*)(void *), VA_SILO_RUNLOOP)(s)
#define hid_mgr()              FN(void *(*)(void), VA_HID_MGR)()
#define mach_to_cf(t)          FN(double (*)(uint64_t), VA_MACH_TO_CF)(t)
#define shared_move(dst, src)  FN(void (*)(SharedPtr *, SharedPtr *), VA_SHARED_MOVE)(dst, src)
#define set_driver(o, d)      FN(void (*)(void *, void *), VA_SET_DRIVER)((o)->base + 0xc0, d)

typedef void (*HIDCallback)(void *, void *, void *, IOHIDEventRef);
#define hid_callback(dev, cb, arg) FN(void (*)(void *, HIDCallback, void *), VA_HID_CALLBACK)(dev, cb, arg)

// ---- 对象布局：基类 0x728，之后是本库字段 ----
#define TS 0x160                 // 最近包时间（15 +0x138）
#define PENDING 0xd8             // 初始配置待发（15 +0xc0）
#define CFG 0xd9                 // 配置载荷（16 63 字节，17 65 字节）
typedef struct { uint8_t buf[0x4f9]; int last; } RSteps;
typedef struct { uint8_t buf[0x35e]; int last; } RAct;
typedef struct { uint8_t buf[0x17f5]; int last; } RPed;
typedef struct Oscar Oscar;
typedef struct { void **vt; Oscar *owner; } Driver;
enum OscarState { STOPPED = -1, STARTING, CONFIG_RETRY, HELLO, RUNNING, FAILED };
struct Oscar {
    uint8_t base[0x728];
    Driver driver;
    os_unfair_lock connection_lock;
    io_connect_t conn;
    enum OscarState state;
    unsigned retries;
    uint64_t retry_ticket;
    SharedPtr hid;
    IONotificationPortRef port;
    io_object_t notif;
    RSteps rs; RAct ra; RPed rp;
};

static Oscar *instance;
static uint64_t next_retry_ticket;

// ---- 虚表副本 ----
#define GROUP VA_GROUP
#define GROUP_SIZE (0x10 + PRIMARY_SIZE + 0x10 + VISITOR_SLOTS * 8)
static const uint16_t SEC[] = {SEC_OFFSETS};
static void **VT;                // 主虚表（group+0x10）
static void **VV;                // visitor 虚表（group+0x10+PRIMARY_SIZE）

// ---- 工具 ----
static void vpush(void *v, const void *e, size_t sz) {
    char **p = v, *b = p[0], *en = p[1], *cap = p[2];
    if (en != cap) { memcpy(en, e, sz); p[1] = en + sz; return; }
    size_t n = b ? (en - b) / sz : 0, nc = n ? n * 2 : 1;
    char *nb = _Znwm(nc * sz);
    if (n) memcpy(nb, b, n * sz);
    memcpy(nb + n * sz, e, sz);
    p[0] = nb; p[1] = nb + (n + 1) * sz; p[2] = nb + nc * sz;
    if (b) _ZdlPv(b);
}
static int cmp_ts(const void *a, const void *b) { double x = *(double *)a, y = *(double *)b; return x < y ? -1 : x > y; }
static void vsort(void *v, size_t sz) {
    char **p = v;
    if (p[0] != p[1]) qsort(p[0], (p[1] - p[0]) / sz, sz, cmp_ts);
}

// 分段重组：pkt[1]=段号 [2..3]=长度 [4..11]=包时间 [12..]=数据；满 max 字节返回 1
static int recon(uint8_t *buf, int *last, uint32_t max, const uint8_t *pkt) {
    uint8_t seg = pkt[1]; uint16_t size = read16(pkt, 2); uint32_t off = seg * 200u;
    if ((seg && *last + 1 != seg) || off + size > max || size > 200 ||
        (size != 200 && off + size != max)) {
        os_log_error(L, "Invalid history segment %u (length %u)", seg, size);
        *last = -1;
        return 0;
    }
    memcpy(buf + off, pkt + 12, size); *last = seg;
    if (off + size == max) {
        *last = -1;
        return 1;
    }
    return 0;
}

// ---- IOKit 通道 ----
static io_connect_t create_oscar(void) {
    io_service_t s = IOServiceGetMatchingService(kIOMasterPortDefault, IOServiceMatching("AppleOscarCMA"));
    if (!s) { os_log_error(L, "AppleOscarCMA service missing."); return 0; }
    io_connect_t c = 0; kern_return_t r = IOServiceOpen(s, mach_task_self(), 1, &c);
    if (r) os_log_error(L, "IOServiceOpen() = 0x%{public}x", r);
    IOObjectRelease(s);
    return c;
}
static kern_return_t oscar_call(Oscar *o, uint32_t sel, const void *d, size_t n) {
    os_unfair_lock_lock(&o->connection_lock);
    if (!o->conn) o->conn = create_oscar();
    size_t z = 0;
    kern_return_t r = o->conn ? IOConnectCallStructMethod(o->conn, sel, d, n, NULL, &z)
                             : 0xe00002c0; // kIOReturnNoDevice
    os_unfair_lock_unlock(&o->connection_lock);
    if (r) os_log_error(L, "IOConnectCallStructMethod(sel %u) = 0x%{public}x", sel, r);
    return r;
}
static bool restart_oscar(Oscar *o) { return oscar_call(o, 1, NULL, 0) == KERN_SUCCESS; }
static bool stop_oscar(Oscar *o) { return oscar_call(o, 2, NULL, 0) == KERN_SUCCESS; }

// ---- 配置 ----
static void start_tick(Oscar *o, int64_t ns);
static void open_hid(Oscar *o);
static void register_messages(Oscar *o);
static void reset_activity(Oscar *o) {
    // 直接在 silo 内调用原版 resetActivity 的 block body。
    struct { uint8_t header[0x20]; Oscar *owner; } context = {.owner = o};
    FN(void (*)(const void *), VA_RESET_ACTIVITY)(&context);
}

static bool configure(Oscar *o, bool reset) {
    if (o->state == STOPPED) return false;
    uint8_t c[0x36], *s = o->base + CFG;
    s[0x1d] = reset;
    memcpy(c, s, 0x1d);                 // 0..0x1c 相同
    c[0x1d] = 0;                        // enableUrgentCal（N56 为 0）
#ifdef LOCATIOND17
    memcpy(c + 0x1e, s + 0x1d, 0x13);   // 17 在 +0x30 多一个字节
    memcpy(c + 0x31, s + 0x31, 4);
    c[0x35] = s[0x36];                  // compassCoex
#else
    memcpy(c + 0x1e, s + 0x1d, 0x17);
    c[0x35] = s[0x35];                  // compassCoex
#endif
    c[0] = 6;
    os_log(L, "Sending new config to Oscar: enableActivity,%u,enableStepCounting,%u,logLevel,%d", c[1], c[2], (int8_t)c[10]);
    size_t n = sizeof c;
#ifdef M7
    // 0x36 -> 0x2f：没有 0x1a、0x1b，0x1d 是 captureMode（12 的初值 4），尾部少 6 字节
    memmove(c + 0x1a, c + 0x1c, 3);
    c[0x1d] = 4;
    memmove(c + 0x1e, c + 0x1f, 0x11);
    n = 0x2f;
#endif
    if (oscar_call(o, 0, c, n) == KERN_SUCCESS) {
        if (U8(o, PENDING)) {
            U8(o, PENDING) = 0;
            finish_config(o);
        }
        o->state = RUNNING;
        o->retries = 0;
        o->retry_ticket = 0;
        return true;
    }
    if (o->state != FAILED) {
        o->state = CONFIG_RETRY;
        if (!o->retry_ticket) start_tick(o, 5 * NSEC_PER_SEC);
    }
    return false;
}
static void start_tick(Oscar *o, int64_t ns) {
    uint64_t ticket = ++next_retry_ticket;
    o->retry_ticket = ticket;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, ns), dispatch_get_global_queue(0, 0), ^{
        silo_async(silo(), ^{
            if (instance != o || o->retry_ticket != ticket) return;
            if (!o->hid.object) open_hid(o);
            if (!o->notif) register_messages(o);
            if ((o->state == CONFIG_RETRY || o->state == HELLO) && !configure(o, false)) {
                if (++o->retries < 9) {
                    start_tick(o, 5 * NSEC_PER_SEC);
                } else {
                    o->state = FAILED;
                    o->retry_ticket = 0;
                    os_log_error(L, "Failed to configure Oscar after retries");
                }
            }
        });
    });
}
// slot 64 configureMotionCoprocessor(bool)
static void v_configure(Oscar *o, bool reset) {
    void *motion_silo = silo();
    if (CFRunLoopGetCurrent() == silo_runloop(motion_silo)) {
        configure(o, reset);
    } else {
        silo_async(motion_silo, ^{ if (instance == o) configure(o, reset); });
    }
}
// slot 65 (bool, queue, handler)
static void v_configure_h(Oscar *o, bool reset, dispatch_queue_t queue, void (^handler)(bool)) {
    silo_sync(silo(), ^{
        bool ok = instance == o && configure(o, reset);
        if (handler && queue) dispatch_async(queue, ^{ handler(ok); });
        else if (handler) handler(ok);
    });
}
// slot 67 startStopMotionCoprocessorUnlocked(bool)
static void v_startstop(Oscar *o, bool on) {
    if (on && (o->state == STOPPED || o->state == STARTING)) {
        os_log(L, "Starting Oscar");
        o->state = STARTING;
        if (restart_oscar(o)) configure(o, true);
    } else if (!on && o->state != STOPPED) {
        os_log(L, "Stopping Oscar");
        if (stop_oscar(o)) {
            o->state = STOPPED;
            o->retry_ticket = 0;
        }
    }
}

// ---- 假驱动：基类命令统一走 this+0xc8 驱动 vtable+0x50 ----
static const uint8_t OPS15[] = {2,3,4,5,6,9,0xb,0xc,0xd,0xe,0xf,0x10,0x11,0x13,0x14,0x15,0x16,0x17,0x18,0x19,0x1a,0x1c,0x1e,0x21,0x22,0x23,0x24,0x26,0x27,0x29,0x2a,0x2c,0x2d};
static kern_return_t drv_send(Driver *driver, const uint8_t *data, size_t len,
                             __unused void *reply, __unused size_t *reply_len) {
    Oscar *o = driver->owner;
    uint8_t op = len ? data[0] : 0;
    if (!memchr(OPS15, op, sizeof OPS15)) { os_log_debug(L, "drop 16-only opcode 0x%x", op); return 0; }
    if (op == 0x11 && len == 12) len = 8;                 // GMM 12 -> 8
    if (op == 6) {                                        // 配置走 configure()
        bool reset = len > 0x1d && data[0x1d];
        silo_async(silo(), ^{ if (instance == o) configure(o, reset); });
        return 0;
    }
#ifdef M7
    if (op == 4 && len > 2) len = 2;                      // 供电状态：没有“充满”和充电器类别
#endif
    kern_return_t result = oscar_call(o, 0, data, len);
    if (result == KERN_SUCCESS || result == (kern_return_t)0xe00002d5) return result; // kIOReturnBusy
    silo_async(silo(), ^{
        if (instance == o && o->state == RUNNING) {
            os_log_error(L, "SendCommand failed after successful start.");
            o->state = FAILED;
            reset_activity(o);
            restart_oscar(o);
        }
    });
    return result;
}
static void *DRV_VT[11];

// ---- visitor ----
static void schedule_initial_config(Oscar *o) {
    o->state = HELLO;
    o->retries = 0;
    U8(o, PENDING) = 1;
    o->rs.last = o->ra.last = o->rp.last = -1;
    start_tick(o, 100000);
}

static void v_hello(Oscar *o, __unused const uint8_t *p) {
    os_log(L, "Hello");
    schedule_initial_config(o);
    reset_activity(o);
}
static void step_entry(Oscar *o, double t, uint32_t cnt, uint8_t stride, uint64_t floors, float active, int ped) {
    _Alignas(8) uint8_t e[0xa0] = {0};
    D(e, 0) = t; D(e, 8) = mach_to_wall(o, t); U32(e, 0x18) = cnt; D(e, 0x28) = stride / 100.0;
    if (ped) { U64(e, 0x30) = floors; D(e, 0x48) = active; }
    vpush((char *)o + STEPV, e, sizeof e);
}
static void v_oldsteps(Oscar *o, const uint8_t *p) {
    uint8_t *b = o->rs.buf; if (!recon(b, &o->rs.last, sizeof o->rs.buf, p)) return;
    unsigned long_count = read16(b, 0);
    if (long_count > (0x1b1 - 0x11) / 13) return;
    update_wall(o);
    double pt = (double)read64(p, 4), ts = D(o, TS);
    for (unsigned i = 0; i < long_count; i++) {
        const uint8_t *e = b + 0x11 + 13 * i;
        step_entry(o, ts + ((double)read64(e, 0) - pt) / 1e6, read32(e, 8), e[12], 0, 0, 0);
    }
    uint32_t cnt = read32(b, 4); uint64_t t = read64(b, 8);
    for (unsigned i = 0; i < b[2]; i++, t += 10000000) {
        const uint8_t *e = b + 0x1b1 + 2 * i;
        if (e[0] < (cnt & 0xff)) cnt += 0x100;
        cnt = (cnt & ~0xffu) | e[0];
        step_entry(o, ts + ((double)t - pt) / 1e6, cnt, e[1], 0, 0, 0);
    }
    vsort((char *)o + STEPV, 0xa0);
    os_log(L, "OldSteps counts Long, %u, Short, %u", long_count, b[2]);
}
static const uint32_t ACT_TYPE[15] = {0x30000,1,2,4,0xc,0x10,0x20,0x40,0x80,0x100,0x200,0x1000,0x2000,0x3000,0x4000};
static void v_oldactivity(Oscar *o, const uint8_t *p) {
    uint8_t *b = o->ra.buf; if (!recon(b, &o->ra.last, sizeof o->ra.buf, p)) return;
    unsigned n = read16(b, 8); uint64_t end = read64(b, 0); double pt = (double)read64(p, 4);
    if (!n || n > sizeof o->ra.buf - 0xa) return;
    uint8_t *list = _Znwm(n * 0xa8); unsigned k = 0;
    for (unsigned i = 0; i < n; i++) {
        uint8_t c = b[0xa + i];
        if (i && !((c ^ b[0xa + i - 1]) & 0x7f)) continue;
        if ((c & 0xf) == 0xf) { os_log_error(L, "#Warning Bad CMCompactActivityType,%u", c & 0xf); continue; }
        update_wall(o);
        uint64_t ti = end - (uint64_t)(n - 1 - i) * 5000000;
        uint8_t *e = list + k++ * 0xa8; memset(e, 0, 0xa8);
        D(e, 0) = D(o, TS);
        D(e, 8) = mach_to_wall(o, D(o, TS) + ((double)ti - pt) / 1e6);
        U32(e, 0x18) = ACT_TYPE[c & 0xf]; U8(e, 0x1c) = (c >> 4) & 3; U8(e, 0x1d) = (c >> 6) & 1;
        U64(e, 0x28) = ti; U8(e, 0x3c) = U8(o, ACTBYTE);
    }
    for (unsigned i = 0; i < k; i++) {
        if (i + 1 < k) notify(o, 1, list + i * 0xa8, 0xa8);
        else vpush((char *)o + ACTV, list + i * 0xa8, 0xa8);
    }
    _ZdlPv(list);
}
static void elev_entry(Oscar *o, double t, uint64_t updown) {
    _Alignas(8) uint8_t e[0x40] = {0};
    D(e, 0) = t; D(e, 8) = mach_to_wall(o, t); U64(e, 0x10) = updown;
    vpush((char *)o + ELEVV, e, sizeof e);
}
static void v_oldped(Oscar *o, const uint8_t *p) {
    uint8_t *b = o->rp.buf; if (!recon(b, &o->rp.last, sizeof o->rp.buf, p)) return;
    unsigned long_count = read16(b, 0);
    if (long_count > (0x445 - 0x25) / 0x21) return;
    update_wall(o);
    double pt = (double)read64(p, 4), ts = D(o, TS);
    for (unsigned i = 0; i < long_count; i++) {
        const uint8_t *e = b + 0x25 + 0x21 * i; double t = ts + ((double)read64(e, 0) - pt) / 1e6;
        float act; memcpy(&act, e + 0x1d, 4);
        step_entry(o, t, read32(e, 8), e[0xc], read64(e, 0xd), act, 1);
        elev_entry(o, t, read64(e, 0x15));
    }
    uint32_t cnt = read32(b, 4), asc = read32(b, 0x11), dsc = read32(b, 0x15);
    uint32_t up = read32(b, 0x19), dn = read32(b, 0x1d);
    uint64_t t = read64(b, 8);
    for (unsigned i = 0; i < b[2]; i++, t += 10000000) {
        const uint8_t *e = b + 0x445 + 0xc * i;
#define WRAP(v, x, m) do { if ((x) < ((v) & (m))) (v) += (m) + 1; (v) = ((v) & ~(uint32_t)(m)) | (x); } while (0)
        WRAP(cnt, e[0], 0xff); WRAP(asc, e[2], 0xff); WRAP(dsc, e[3], 0xff);
        WRAP(up, read16(e, 4), 0xffff); WRAP(dn, read16(e, 6), 0xffff);
        float act; memcpy(&act, e + 8, 4);
        double tt = ts + ((double)t - pt) / 1e6;
        step_entry(o, tt, cnt, e[1], asc | (uint64_t)dsc << 32, act, 1);
        elev_entry(o, tt, up | (uint64_t)dn << 32);
    }
    vsort((char *)o + STEPV, 0xa0); vsort((char *)o + ELEVV, 0x40);
}
static void v_firststep(__unused Oscar *o, const uint8_t *p) { os_log(L, "First step was detected %llu microseconds ago.", read64(p, 4)); }
static void v_drop(__unused Oscar *o, const uint8_t *p) { os_log(L, "dropDuration,%f", read32(p, 1) / 1e6); }
static void v_rate(__unused Oscar *o, const uint8_t *p) {
    os_log(L, "DeviceType,%u,SampleInterval,%u,ReportInterval,%u,FifoDepth,%u", p[1], read32(p, 2), read32(p, 6), read32(p, 10));
}
// visitor thunk：visitor 子对象在 this+0x98
#define TH(n, f) static void n(void *v, const uint8_t *p) { f((Oscar *)((char *)v - 0x98), p); }
TH(t_hello, v_hello) TH(t_oldsteps, v_oldsteps) TH(t_oldact, v_oldactivity) TH(t_first, v_firststep) TH(t_drop, v_drop)

// ---- 收包：转换 15 格式后交给 16 onMotionCoprocessor ----
static void emulate(Oscar *o, const uint8_t *p, double t, void (*h)(Oscar *, const uint8_t *)) {
    D(o, TS) = t; if (h) h(o, p); if (!U8(o, NOBUF)) notify_buffered(o);
}
static void on_event(void *refcon, __unused void *a, __unused void *b, IOHIDEventRef ev) {
    Oscar *o = refcon; uint8_t *d = NULL; long n = 0;
    IOHIDEventGetVendorDefinedData(ev, &d, &n);
    if (!d || n <= 0) { os_log_error(L, "Empty payload"); return; }
    double t = mach_to_cf(IOHIDEventGetTimeStamp(ev));
    uint8_t x[0x80] = {0};
#ifdef M7
    uint8_t m[0x69] = {0};
    if (d[0] == 0x03 && n == 0x5d) {                      // 0x58 处少一个时间，尾部少标志
        memcpy(m, d, 0x58); memcpy(m + 0x60, d + 0x58, 5); d = m; n = 0x69;
    } else if (d[0] == 0x04 && n == 0x3d) {
        memcpy(m, d, 0x3d); d = m; n = 0x41;
    }
#endif
    switch (d[0]) {
    case 0x03: if (n != 105) break;                       // MotionStateUpdate 105 -> 119
        memcpy(x, d, 0x44); memcpy(x + 0x5e, d + 0x50, 0x19); on_coproc(o, x, 119, &t); return;
    case 0x04: if (n != 65) break;                        // StepCountUpdate 65 -> 64
        memcpy(x, d, 0x30); x[3] = d[0x30]; memcpy(x + 0x34, d + 0x31, 0xc); on_coproc(o, x, 64, &t); return;
    case 0x34: if (n != 41) break;                        // KFFilteredPressure 41 -> 45
#ifdef LOCATIOND17
        // 17 在 16 的 +0x1d 又插了 absAltUnc（float）
        memcpy(x, d, 0x11); memcpy(x + 0x15, d + 0x11, 8); memcpy(x + 0x21, d + 0x19, 0x10); on_coproc(o, x, 49, &t); return;
    case 0x18: os_log_debug(L, "drop packet 0x18"); return;   // 17 改成 89 字节，基类处理函数是空的
#else
        memcpy(x, d, 0x11); memcpy(x + 0x15, d + 0x11, 0x18); on_coproc(o, x, 45, &t); return;
#endif
    case 0x10: if (n == 14) emulate(o, d, t, v_rate); return;
    case 0x13: if (n == 212) emulate(o, d, t, v_oldped); return;
    case 0x1a:
        if (n == 8) {
            os_log(L, "UrgentMiniCal requested");
            emulate(o, d, t, NULL);
        }
        return;
    case 0x16: if (n == 95) emulate(o, d, t, NULL); return;
    case 0x31: case 0x33: os_log_debug(L, "drop Kappa packet 0x%x", d[0]); return;
    }
    on_coproc(o, d, n, &t);
}

// ---- AppleOscar 消息 ----
static void on_message(void *refcon, __unused io_service_t s, uint32_t type, __unused void *arg) {
    Oscar *o = refcon;
    switch (type) {
    case 0xe3ff8100: os_log(L, "Received kAppleOscarMessageTimesync"); break;
    case 0xe3ff8101:
        os_log(L, "Received kAppleOscarMessageBoot");
        if (o->state != STOPPED && o->state != HELLO) schedule_initial_config(o);
        break;
    case 0xe3ff8102: os_log(L, "Received kAppleOscarMessageShutdown"); reset_activity(o); break;
    case 0xe3ff8103: os_log(L, "Received kAppleOscarMessagePanic"); reset_activity(o); break;
    default: return;
    }
}
static void register_messages(Oscar *o) {
    io_service_t s = IOServiceGetMatchingService(kIOMasterPortDefault, IOServiceMatching("AppleOscarCMA"));
    if (!s) { os_log_error(L, "AppleOscarCMA service missing."); return; }
    o->port = IONotificationPortCreate(kIOMasterPortDefault);
    if (!o->port) {
        IOObjectRelease(s);
        return;
    }
    kern_return_t r = IOServiceAddInterestNotification(o->port, s, "IOGeneralInterest", on_message, o, &o->notif);
    IOObjectRelease(s);
    if (r) {
        os_log_error(L, "Could not add interest notification. Error code: %d", r);
        IONotificationPortDestroy(o->port);
        o->port = NULL;
        return;
    }
    CFRunLoopAddSource(silo_runloop(silo()), IONotificationPortGetRunLoopSource(o->port), kCFRunLoopDefaultMode);
}

// ---- 构造 ----
static void configure_defaults(Oscar *o, void *motion_silo) {
    uint8_t *cfg = o->base + CFG;
    cfg[0] = 6;
    cfg[1] = oscar_activity();
    cfg[2] = ((uint8_t (*)(Oscar *))VT[SLOT_COUNTS_STEPS])(o);
    SharedPtr defaults = {0};
    call_shared(A(VA_DEFAULTS), &defaults, motion_silo, NULL);
    if (!defaults.object) return;
    typedef void (*ReadPreference)(void *, const char *, void *, int);
    ReadPreference read_byte = FN(ReadPreference, VA_READ_BYTE);
    read_byte(defaults.object, "OscarActivityForceCodeTransition", cfg + 3, -1);
    read_byte(defaults.object, "OscarStepCountingForceCodeTransition", cfg + 4, -1);
    FN(ReadPreference, VA_READ_DICT)(defaults.object, "UserConfig", o->base + 0x158, -1);
    int log_level = os_log_type_enabled(L, OS_LOG_TYPE_DEBUG) ? 1 : -1;
    FN(ReadPreference, VA_READ_INT)(defaults.object, "OscarLogLevel", &log_level, -1);
    cfg[10] = (uint8_t)log_level;
    SharedPtr empty = {0};
    shared_move(&defaults, &empty);
}

static void open_hid(Oscar *o) {
    const struct { uint32_t page, usage; uint8_t flag; } match = {0xff00, 0x0e, 0};
    call_shared(A(VA_HID_OPEN), &o->hid, hid_mgr(), &match);
    if (o->hid.object) hid_callback(o->hid.object, on_event, o);
}

static void destroy(Oscar *o) {
    silo_sync(silo(), ^{
        instance = NULL;
        set_driver(o, NULL);
        if (o->hid.object) hid_callback(o->hid.object, NULL, NULL);
        SharedPtr empty = {0};
        shared_move(&o->hid, &empty);
        if (o->notif) IOObjectRelease(o->notif);
        if (o->port) IONotificationPortDestroy(o->port);
        if (o->conn) IOServiceClose(o->conn);
        base_dtor(o);
    });
}

static void delete_oscar(Oscar *o) {
    destroy(o);
    _ZdlPv(o);
}

static void destroy_from_visitor(void *visitor) {
    destroy((Oscar *)((char *)visitor - 0x98));
}

static void delete_from_visitor(void *visitor) {
    delete_oscar((Oscar *)((char *)visitor - 0x98));
}

static void *create(bool flag) {
    if (instance) return instance;
    Oscar *o = _Znwm(sizeof *o);
    memset(o, 0, sizeof *o);
    base_ctor(o, "CLOscar", NOTE_SLOTS, flag);
    PTR(o, 0) = VT;
    for (unsigned i = 0; i < sizeof SEC / sizeof SEC[0]; i++) {
        PTR(o, 0x20 + 8 * i) = (char *)VT + SEC[i];
    }
    PTR(o, 0x98) = VV;
    o->rs.last = o->ra.last = o->rp.last = -1;
    o->driver = (Driver){DRV_VT, o};
    set_driver(o, &o->driver);
    instance = o;
    void *motion_silo = silo();
    configure_defaults(o, motion_silo);
    uint64_t k = caps(), k2 = caps2();
    uint32_t f = ((k >> 28) & 1) << 1;
    if (k & 0x10000008) f |= 0x40;
    f |= (k2 >> 2) & 4; f |= (k >> 8) & 8;
    set_features(o, f, flag);
    silo_async(motion_silo, ^{
        if (instance != o) return;
        open_hid(o);
        if (!flag) {
            register_messages(o);
            configure(o, true);
        }
    });
    return o;
}

__attribute__((constructor)) static void init(void) {
    S = (uintptr_t)_dyld_get_image_header(0) - 0x100000000;
    L = os_log_create("com.apple.locationd.Motion", "Oscar");
    void **g = malloc(GROUP_SIZE); memcpy(g, A(GROUP), GROUP_SIZE);
    VT = (void **)((char *)g + 0x10); VV = (void **)((char *)VT + PRIMARY_SIZE);
    VT[0] = destroy;
    VT[1] = delete_oscar;
    VT[SLOT_CONFIGURE] = v_configure; VT[SLOT_CONFIGURE_H] = v_configure_h;
    VT[SLOT_STARTSTOP] = v_startstop; VT[SLOT_HELLO] = v_hello;
    VV[0] = destroy_from_visitor;
    VV[1] = delete_from_visitor;
    VV[8] = t_hello; VV[9] = t_oldsteps; VV[11] = t_oldact; VV[12] = t_first; VV[15] = t_drop;
    DRV_VT[10] = drv_send;
    *(void **)A(FACTORY_SLOT) = create;
}
