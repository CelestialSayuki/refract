// 触摸屏 HID 服务插件。iOS 内核的 AppleMultitouchN1SPI 在 IOCFPlugInTypes 里声明 iOS 路径
// AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin，本插件放在该路径，代理 macOS 原生的 MultitouchHID
// （AppleMultitouchDriver.kext 里，只在 DSC 中）：原生插件按 parser-type 1 走内嵌触摸屏管理器
// （MTSimpleEmbeddedHIDManager，同 iOS），出 iOS 式 digitizer 触摸事件；macOS 的 NX 翻译器只认声明为
// 鼠标/指针的服务发出的 Pointer/Scroll 事件，这里把服务声明改成指针，把触摸翻译成：
//   单指：绝对坐标指针，快速点按单击，按住超过 HOLD 或移动超过 SLOP 即左键拖拽；
//   双指：滑动为带阶段的像素滚动，轻点为右键。
// 横屏由 SkyLight 内部按 90° 合成；iBEC 把同一角度写进 DT /chosen display-rotation（R，iBoot 顺时针角度）；
// 绝对指针的归一化坐标落在横屏桌面上，而触摸面板始终按竖屏出坐标，所以启动时读同一个 R，
// 按界面相对面板的角度 (360-R)%360 把触摸点换到屏幕坐标系。macOS 12 没有触摸屏到显示器的系统映射，
// 原生 GraphicsOrientation 只把方向报给固件，不改坐标。不问 WindowServer：CGMainDisplayID 在 HID 线程里会断言 abort。
// 原生管理器要先设 TouchDetectionMode（iOS 由 backboardd 设）才派发，打开时设 0（非 253..255 即放行）。
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOCFPlugIn.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <mach/mach_time.h>
#include <math.h>
#include <notify.h>
#include <os/log.h>
#include <stdlib.h>

#define REAL "/System/Library/Extensions/AppleMultitouchDriver.kext/Contents/PlugIns/" \
             "MultitouchHID.plugin/Contents/MacOS/MultitouchHID"

typedef struct __IOHIDEvent *IOHIDEventRef;
typedef uint32_t IOHIDEventType, IOHIDEventField;
typedef void (*IOHIDServiceEventCallback)(void *target, void *refcon, void *sender, IOHIDEventRef event,
                                          IOOptionBits options);
extern IOHIDEventType IOHIDEventGetType(IOHIDEventRef);
extern CFArrayRef IOHIDEventGetChildren(IOHIDEventRef);
extern uint64_t IOHIDEventGetTimeStamp(IOHIDEventRef);
extern double IOHIDEventGetFloatValue(IOHIDEventRef, IOHIDEventField);
extern CFIndex IOHIDEventGetIntegerValue(IOHIDEventRef, IOHIDEventField);
extern IOHIDEventRef IOHIDEventCreate(CFAllocatorRef, IOHIDEventType, uint64_t, IOOptionBits);
extern void IOHIDEventSetFloatValue(IOHIDEventRef, IOHIDEventField, double);
extern void IOHIDEventSetIntegerValue(IOHIDEventRef, IOHIDEventField, CFIndex);
extern void IOHIDEventSetPhase(IOHIDEventRef, uint16_t);
extern void IOHIDEventAppendEvent(IOHIDEventRef, IOHIDEventRef, IOOptionBits);

enum { TYPE_BUTTON = 2, TYPE_DIGITIZER = 11, TYPE_POINTER = 17, TYPE_SCROLL = 6, OPTION_ABSOLUTE = 1 };
#define FIELD(type, n) (((type) << 16) | (n))
#define DIGITIZER_X FIELD(TYPE_DIGITIZER, 0)
#define DIGITIZER_Y FIELD(TYPE_DIGITIZER, 1)
#define DIGITIZER_TOUCH FIELD(TYPE_DIGITIZER, 9)
#define POINTER_X FIELD(TYPE_POINTER, 0)
#define POINTER_Y FIELD(TYPE_POINTER, 1)
#define POINTER_BUTTONS FIELD(TYPE_POINTER, 3)
#define BUTTON_MASK FIELD(TYPE_BUTTON, 0)
#define BUTTON_NUMBER FIELD(TYPE_BUTTON, 1)
#define BUTTON_CLICKS FIELD(TYPE_BUTTON, 2)
#define BUTTON_PRESSURE FIELD(TYPE_BUTTON, 3)
#define BUTTON_STATE FIELD(TYPE_BUTTON, 4)
#define SCROLL_X FIELD(TYPE_SCROLL, 0)
#define SCROLL_Y FIELD(TYPE_SCROLL, 1)
#define SCROLL_PIXELS FIELD(TYPE_SCROLL, 3)
enum { PHASE_BEGAN = 1, PHASE_CHANGED = 2, PHASE_ENDED = 4 };

#define HOLD 0.15        // 秒：单指按住多久开始拖拽
#define SLOP 0.012       // 归一化屏幕距离：移动超过即拖拽 / 双指不算轻点
#define TAP2 0.30        // 秒：双指轻点上限
#define SCROLL_SCALE 2048.0   // 归一化位移 → 滚动像素

typedef struct {        // IOHIDServiceInterface2（IOHIDFamily IOHIDNXEventRouter 的函数表顺序）
    IUNKNOWN_C_GUTS;
    boolean_t (*open)(void *self, IOOptionBits options);
    void (*close)(void *self, IOOptionBits options);
    CFTypeRef (*copyProperty)(void *self, CFStringRef key);
    boolean_t (*setProperty)(void *self, CFStringRef key, CFTypeRef property);
    void (*setEventCallback)(void *self, IOHIDServiceEventCallback callback, void *target, void *refcon);
    void (*scheduleWithDispatchQueue)(void *self, dispatch_queue_t queue);
    void (*unscheduleFromDispatchQueue)(void *self, dispatch_queue_t queue);
    IOHIDEventRef (*copyEvent)(void *self, IOHIDEventType type, IOHIDEventRef matching, IOOptionBits options);
    IOReturn (*setOutputEvent)(void *self, IOHIDEventRef event);
} ServiceVtbl;

enum { IDLE, PENDING, DRAG, TWO, DONE };
typedef struct { double x, y; } Spot;

static int rotation;                            // 界面相对面板的角度，start 时由 DT 算出，之后随自动旋转更新
// 自动旋转代理（refract-rotate）转屏后把 (360-R)%360（R 为 SkyLight 内部角度）写进这个 Darwin 通知的状态（(1<<16)|R），
// 没有代理或没写过时状态为 0，沿用 DT 的值。状态里的角度与 DT display-rotation 同义（开机默认横屏 = 270，对应 SkyLight 内部 90）。
#define ROTATION_NOTE "com.refract.display-rotation"
static int rotation_token = -1;
static void follow_rotation(void) {
    uint64_t state = 0;
    if (rotation_token >= 0 && notify_get_state(rotation_token, &state) == 0 && (state >> 16) == 1)
        rotation = (360 - (int)(state & 0xFFFF) % 360) % 360;
}
// 面板坐标（竖屏，左上原点）→ 屏幕坐标。90：界面顶边在面板左边（上机点四角验证过）
static Spot orient(int rotation, Spot s) {
    switch (rotation) {
    case 90: return (Spot){1 - s.y, s.x};
    case 180: return (Spot){1 - s.x, 1 - s.y};
    case 270: return (Spot){s.y, 1 - s.x};
    default: return s;
    }
}

typedef struct {
    IOCFPlugInInterface *plugin_vtbl;           // 接口指针 = &plugin_vtbl / &service_vtbl
    ServiceVtbl *service_vtbl;
    IOCFPlugInInterface **real;
    ServiceVtbl **real_service;
    UInt32 refs;
    IOHIDServiceEventCallback callback;
    void *target, *refcon;
    int mode, buttons;                          // 手势状态、上次按键掩码
    double t0, moved;
    Spot p0, cur, centroid;
} Proxy;

static os_log_t logger;
static mach_timebase_info_data_t timebase;
#define LOG(...) os_log(logger, __VA_ARGS__)
#define FROM_PLUGIN(self) ((Proxy *)(self))
#define FROM_SERVICE(self) ((Proxy *)((char *)(self) - offsetof(Proxy, service_vtbl)))

// ---- 触摸 → 指针/滚动 ----
static double seconds(uint64_t t) { return (double)t * timebase.numer / timebase.denom / 1e9; }
static double dist(Spot a, Spot b) { return hypot(a.x - b.x, a.y - b.y); }

static void emit(Proxy *p, IOHIDEventRef e) {
    if (p->callback) p->callback(p->target, p->refcon, &p->service_vtbl, e, 0);
    CFRelease(e);
}

// 同内核 IOHIDEvent::absolutePointerEvent：绝对指针 + 每个变化的按键附一个 Button 子事件（翻译器靠它出按下/抬起）
static void pointer(Proxy *p, uint64_t ts, Spot at, int buttons) {
    IOHIDEventRef e = IOHIDEventCreate(NULL, TYPE_POINTER, ts, OPTION_ABSOLUTE);
    IOHIDEventSetFloatValue(e, POINTER_X, fmin(fmax(at.x, 0), 1));
    IOHIDEventSetFloatValue(e, POINTER_Y, fmin(fmax(at.y, 0), 1));
    IOHIDEventSetIntegerValue(e, POINTER_BUTTONS, buttons);
    for (int i = 0, delta = buttons ^ p->buttons; delta; i++, delta >>= 1) {
        if (!(delta & 1)) continue;
        int down = (buttons >> i) & 1;
        IOHIDEventRef b = IOHIDEventCreate(NULL, TYPE_BUTTON, ts, OPTION_ABSOLUTE);
        IOHIDEventSetIntegerValue(b, BUTTON_MASK, buttons);
        IOHIDEventSetIntegerValue(b, BUTTON_NUMBER, i + 1);
        IOHIDEventSetIntegerValue(b, BUTTON_STATE, down);
        IOHIDEventSetFloatValue(b, BUTTON_PRESSURE, down);
        IOHIDEventSetIntegerValue(b, BUTTON_CLICKS, 1);
        IOHIDEventAppendEvent(e, b, 0);
        CFRelease(b);
    }
    p->buttons = buttons;
    emit(p, e);
}

static void scroll(Proxy *p, uint64_t ts, double dx, double dy, uint16_t phase) {
    IOHIDEventRef e = IOHIDEventCreate(NULL, TYPE_SCROLL, ts, 0);
    IOHIDEventSetFloatValue(e, SCROLL_X, dx);
    IOHIDEventSetFloatValue(e, SCROLL_Y, dy);
    IOHIDEventSetIntegerValue(e, SCROLL_PIXELS, 1);
    IOHIDEventSetPhase(e, phase);
    emit(p, e);
}

static void touches(Proxy *p, IOHIDEventRef event) {
    uint64_t ts = IOHIDEventGetTimeStamp(event);
    double now = seconds(ts);
    CFArrayRef children = IOHIDEventGetChildren(event);
    if (p->mode == IDLE) follow_rotation();           // 只在一次触摸开始时更新，手势中途不换坐标系
    int count = 0; Spot sum = {0, 0}, first = p->cur;
    for (CFIndex i = 0, n = children ? CFArrayGetCount(children) : 0; i < n; i++) {
        IOHIDEventRef finger = (IOHIDEventRef)CFArrayGetValueAtIndex(children, i);
        if (IOHIDEventGetType(finger) != TYPE_DIGITIZER || !IOHIDEventGetIntegerValue(finger, DIGITIZER_TOUCH)) continue;
        Spot at = orient(rotation, (Spot){IOHIDEventGetFloatValue(finger, DIGITIZER_X), IOHIDEventGetFloatValue(finger, DIGITIZER_Y)});
        if (!count) first = at;
        sum.x += at.x, sum.y += at.y, count++;
    }
    Spot centroid = count ? (Spot){sum.x / count, sum.y / count} : p->centroid;
    if (p->mode == IDLE && count) {
        p->mode = PENDING, p->t0 = now, p->p0 = p->cur = first;
        pointer(p, ts, first, 0);
        if (count < 2) return;
    }
    if (count >= 2 && p->mode == PENDING) {
        p->mode = TWO, p->moved = 0, p->centroid = centroid;
        scroll(p, ts, 0, 0, PHASE_BEGAN);
        return;
    }
    switch (p->mode) {
    case PENDING:
        if (!count) {                                   // 快速点按：单击
            pointer(p, ts, p->p0, 1);
            pointer(p, ts, p->p0, 0);
            p->mode = IDLE;
        } else {
            p->cur = first;
            if (now - p->t0 > HOLD || dist(first, p->p0) > SLOP) {
                pointer(p, ts, p->p0, 1);
                pointer(p, ts, first, 1);
                p->mode = DRAG;
            }
        }
        break;
    case DRAG:
        if (!count) { pointer(p, ts, p->cur, 0); p->mode = IDLE; }
        else if (first.x != p->cur.x || first.y != p->cur.y) { p->cur = first; pointer(p, ts, first, 1); }
        break;
    case TWO:
        if (count >= 2) {
            double dx = centroid.x - p->centroid.x, dy = centroid.y - p->centroid.y;
            if (dx || dy) {                             // 手指上移 = 内容上移（自然滚动）
                p->moved += fabs(dx) + fabs(dy);
                scroll(p, ts, dx * SCROLL_SCALE, dy * SCROLL_SCALE, PHASE_CHANGED);
            }
            p->centroid = centroid;
        } else {                                        // 抬起一指即结束本次双指手势
            scroll(p, ts, 0, 0, PHASE_ENDED);
            if (now - p->t0 < TAP2 && p->moved < SLOP) {
                pointer(p, ts, p->cur, 2);
                pointer(p, ts, p->cur, 0);
            }
            p->mode = count ? DONE : IDLE;
        }
        break;
    case DONE:
        if (!count) p->mode = IDLE;
        break;
    }
}

static void on_event(void *target, void *refcon, void *sender, IOHIDEventRef event, IOOptionBits options) {
    Proxy *p = target;
    if (IOHIDEventGetType(event) == TYPE_DIGITIZER) touches(p, event);
    else if (p->callback) p->callback(p->target, p->refcon, &p->service_vtbl, event, options);
}

// ---- IUnknown ----
static ULONG add_ref(void *self) { return ++FROM_PLUGIN(self)->refs; }
static ULONG release(void *self) {
    Proxy *p = FROM_PLUGIN(self);
    if (--p->refs) return p->refs;
    if (p->real_service) (*p->real_service)->Release(p->real_service);
    (*p->real)->Release(p->real);
    free(p);
    return 0;
}
static HRESULT query_interface(void *self, REFIID iid, LPVOID *out) {
    Proxy *p = FROM_PLUGIN(self);
    CFUUIDRef uuid = CFUUIDCreateFromUUIDBytes(NULL, iid);
    HRESULT result = S_OK;
    if (CFEqual(uuid, IUnknownUUID) || CFEqual(uuid, kIOCFPlugInInterfaceID)) {
        *out = &p->plugin_vtbl;
        add_ref(p);
    } else {                                    // 唯一的另一个接口：IOHIDServiceInterface2
        void *real = NULL;
        result = (*p->real)->QueryInterface(p->real, iid, &real);
        if (result == S_OK) {
            if (p->real_service) (*p->real_service)->Release(p->real_service);
            p->real_service = real;
            *out = &p->service_vtbl;
            add_ref(p);
        } else {
            *out = NULL;
        }
    }
    CFRelease(uuid);
    return result;
}
static HRESULT service_query(void *self, REFIID iid, LPVOID *out) { return query_interface(FROM_SERVICE(self), iid, out); }
static ULONG service_add_ref(void *self) { return add_ref(FROM_SERVICE(self)); }
static ULONG service_release(void *self) { return release(FROM_SERVICE(self)); }

// ---- IOCFPlugInInterface ----
static IOReturn probe(void *self, CFDictionaryRef table, io_service_t service, SInt32 *order) {
    Proxy *p = FROM_PLUGIN(self);
    return (*p->real)->Probe(p->real, table, service, order);
}
static void read_rotation(void) {
    io_registry_entry_t chosen = IORegistryEntryFromPath(kIOMainPortDefault, "IODeviceTree:/chosen");
    CFDataRef data = chosen ? IORegistryEntryCreateCFProperty(chosen, CFSTR("display-rotation"), NULL, 0) : NULL;
    uint32_t r = 0;
    if (data && CFGetTypeID(data) == CFDataGetTypeID() && CFDataGetLength(data) >= 4)
        CFDataGetBytes(data, CFRangeMake(0, 4), (UInt8 *)&r);
    if (data) CFRelease(data);
    if (chosen) IOObjectRelease(chosen);
    rotation = (360 - r % 360) % 360;
    LOG("display-rotation %u → 触摸旋转 %d", r, rotation);
}
static IOReturn start(void *self, CFDictionaryRef table, io_service_t service) {
    Proxy *p = FROM_PLUGIN(self);
    read_rotation();
    notify_register_check(ROTATION_NOTE, &rotation_token);
    IOReturn r = (*p->real)->Start(p->real, table, service);
    if (r) LOG("原生 MultitouchHID Start 失败 %#x", r);
    return r;
}
static IOReturn stop(void *self) {
    Proxy *p = FROM_PLUGIN(self);
    return (*p->real)->Stop(p->real);
}

// ---- IOHIDServiceInterface2 ----
#define REAL_SERVICE(self) Proxy *p = FROM_SERVICE(self); ServiceVtbl **s = p->real_service
static boolean_t open_(void *self, IOOptionBits options) {
    REAL_SERVICE(self);
    boolean_t r = (*s)->open(s, options);
    int zero = 0;
    CFNumberRef mode = CFNumberCreate(NULL, kCFNumberIntType, &zero);
    (*s)->setProperty(s, CFSTR("TouchDetectionMode"), mode);
    CFRelease(mode);
    return r;
}
static void close_(void *self, IOOptionBits options) { REAL_SERVICE(self); (*s)->close(s, options); }

static CFNumberRef number(int v) { return CFNumberCreate(NULL, kCFNumberIntType, &v); }
static CFDictionaryRef usage_pair(int page, int usage) {
    CFNumberRef values[] = {number(page), number(usage)};
    CFStringRef keys[] = {CFSTR("DeviceUsagePage"), CFSTR("DeviceUsage")};
    CFDictionaryRef d = CFDictionaryCreate(NULL, (const void **)keys, (const void **)values, 2,
                                           &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFRelease(values[0]), CFRelease(values[1]);
    return d;
}
static CFTypeRef copy_property(void *self, CFStringRef key) {
    REAL_SERVICE(self);
    if (CFEqual(key, CFSTR("PrimaryUsagePage"))) return number(1);         // Generic Desktop
    if (CFEqual(key, CFSTR("PrimaryUsage"))) return number(2);             // Mouse
    if (CFEqual(key, CFSTR("HIDPointerButtonCount"))) return number(3);
    if (CFEqual(key, CFSTR("DeviceUsagePairs"))) {
        CFDictionaryRef pairs[] = {usage_pair(1, 2), usage_pair(1, 1), usage_pair(13, 4)};
        CFArrayRef a = CFArrayCreate(NULL, (const void **)pairs, 3, &kCFTypeArrayCallBacks);
        for (int i = 0; i < 3; i++) CFRelease(pairs[i]);
        return a;
    }
    return (*s)->copyProperty(s, key);
}
static boolean_t set_property(void *self, CFStringRef key, CFTypeRef value) {
    REAL_SERVICE(self);
    return (*s)->setProperty(s, key, value);
}
static void set_event_callback(void *self, IOHIDServiceEventCallback callback, void *target, void *refcon) {
    REAL_SERVICE(self);
    p->callback = callback, p->target = target, p->refcon = refcon;
    (*s)->setEventCallback(s, on_event, p, NULL);
}
static void schedule(void *self, dispatch_queue_t queue) { REAL_SERVICE(self); (*s)->scheduleWithDispatchQueue(s, queue); }
static void unschedule(void *self, dispatch_queue_t queue) { REAL_SERVICE(self); (*s)->unscheduleFromDispatchQueue(s, queue); }
static IOHIDEventRef copy_event(void *self, IOHIDEventType type, IOHIDEventRef matching, IOOptionBits options) {
    REAL_SERVICE(self);
    return (*s)->copyEvent(s, type, matching, options);
}
static IOReturn set_output_event(void *self, IOHIDEventRef event) {
    REAL_SERVICE(self);
    return (*s)->setOutputEvent(s, event);
}

static IOCFPlugInInterface plugin_table = {
    NULL, query_interface, add_ref, release, 1, 0, probe, start, stop,
};
static ServiceVtbl service_table = {
    NULL, service_query, service_add_ref, service_release,
    open_, close_, copy_property, set_property, set_event_callback, schedule, unschedule, copy_event,
    set_output_event,
};

void *IOHIDPlugInFactory(CFAllocatorRef allocator, CFUUIDRef type) {
    static void *(*real_factory)(CFAllocatorRef, CFUUIDRef);
    if (!logger) logger = os_log_create("com.refract.touch", "plugin"), mach_timebase_info(&timebase);
    if (!real_factory) {
        void *handle = dlopen(REAL, RTLD_NOW);
        if (handle) real_factory = (void *(*)(CFAllocatorRef, CFUUIDRef))dlsym(handle, "IOHIDPlugInFactory");
        if (!real_factory) { LOG("原生 MultitouchHID 载入失败: %{public}s", dlerror()); return NULL; }
    }
    IUnknownVTbl **unknown = real_factory(allocator, type);
    if (!unknown) return NULL;
    IOCFPlugInInterface **real = NULL;
    HRESULT r = (*unknown)->QueryInterface(unknown, CFUUIDGetUUIDBytes(kIOCFPlugInInterfaceID), (LPVOID *)&real);
    (*unknown)->Release(unknown);
    if (r != S_OK || !real) return NULL;
    Proxy *p = calloc(1, sizeof *p);
    p->plugin_vtbl = &plugin_table, p->service_vtbl = &service_table, p->real = real, p->refs = 1;
    return &p->plugin_vtbl;
}
