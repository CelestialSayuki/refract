// 自动旋转代理（LaunchAgent，在 LoginWindow 与 Aqua 会话里都运行）：
// 1) 启动时及显示器配置变更时，读取 SkyLight 当前真实旋转角度（CGDisplayRotation）并同步写进 Darwin 通知
//    com.refract.display-rotation，确保无论重启恢复持久化旋转、登录窗口、还是系统偏好设置手动转屏，
//    触摸插件（touch_plugin.c）始终与画面方向一致。
// 2) 读 Oscar 加速度计，判定界面方向，用 SkyLight 转屏并同步更新通知。
// R = SkyLight 内部角度：0 竖屏 Home 在下，90 横屏 Home 在左（开机默认），180 竖屏倒置，270 横屏 Home 在右。
// 通知里放的是 DT /chosen display-rotation 风格的值 (360-R)%360（开机默认 R=90 对应 DT 的 270），插件按 (360-值)%360 取触摸角度，即 R。
// SkyLight 的对外角度 = (R - 90) mod 360（native_rotation.py 把横屏当 0°），因此 R = (CGDisplayRotation + 90) mod 360。
// 加速度计约定同 iOS：读数是设备坐标里"向下"的方向，x 右、y 上、z 出屏；上机实测四个姿势与下面的判定一致。
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CoreGraphics.h>
#include <dlfcn.h>
#include <math.h>
#include <notify.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>

typedef struct __IOHIDEventSystemClient *ClientRef;
typedef struct __IOHIDServiceClient *ServiceRef;
typedef struct __IOHIDEvent *EventRef;
extern ClientRef IOHIDEventSystemClientCreateWithType(CFAllocatorRef, int, CFDictionaryRef);
extern void IOHIDEventSystemClientSetMatching(ClientRef, CFDictionaryRef);
extern CFArrayRef IOHIDEventSystemClientCopyServices(ClientRef);
extern int IOHIDServiceClientSetProperty(ServiceRef, CFStringRef, CFTypeRef);
extern void IOHIDEventSystemClientScheduleWithRunLoop(ClientRef, CFRunLoopRef, CFStringRef);
extern void IOHIDEventSystemClientRegisterEventCallback(ClientRef, void *, void *, void *);
extern int IOHIDEventGetType(EventRef);
extern double IOHIDEventGetFloatValue(EventRef, int);

#define NOTE "com.refract.display-rotation"
enum { ACCEL = 13, STABLE = 12 };                       // 50 ms × 12 ≈ 0.6 s 稳定才转
static int (*set_rotation)(uint32_t display, int rotation);
static int current = -1, candidate = -1, stable, token;
static double fx, fy, fz;

static int read_display_r(void) {
    int reported = ((int)llround(CGDisplayRotation(CGMainDisplayID())) % 360 + 360) % 360;
    return (reported + 90) % 360;
}
static void publish(int r) {
    notify_set_state(token, (1ULL << 16) | (uint64_t)((360 - r) % 360));
    notify_post(NOTE);
    current = r;
}
static void sync_from_display(void) {
    int r = read_display_r();
    if (r != current) {
        publish(r);
        fprintf(stderr, "sync R=%d (reported=%d)\n", r, (r + 270) % 360);
    }
}
static void on_reconfig(CGDirectDisplayID display, CGDisplayChangeSummaryFlags flags, void *user) {
    (void)display; (void)flags; (void)user;
    sync_from_display();
}
static void on_poll(CFRunLoopTimerRef timer, void *info) {
    (void)timer; (void)info;
    sync_from_display();
}
static int classify(double x, double y, double z) {     // 平放或倾斜不够：-1（保持当前方向）
    if (fabs(z) > 0.85) return -1;
    if (fabs(x) > fabs(y)) return fabs(x) < 0.6 ? -1 : (x > 0 ? 90 : 270);
    return fabs(y) < 0.6 ? -1 : (y < 0 ? 0 : 180);
}
static void apply(int r) {
    int rc = set_rotation(CGMainDisplayID(), (r + 270) % 360);
    if (rc == 0) publish(r);
    fprintf(stderr, "rotate R=%d rc=%d\n", r, rc);
}
static void on_event(void *t, void *r, void *s, EventRef e) {
    (void)t; (void)r; (void)s;
    if (IOHIDEventGetType(e) != ACCEL) return;
    fx += (IOHIDEventGetFloatValue(e, ACCEL << 16) - fx) * 0.2;
    fy += (IOHIDEventGetFloatValue(e, (ACCEL << 16) | 1) - fy) * 0.2;
    fz += (IOHIDEventGetFloatValue(e, (ACCEL << 16) | 2) - fz) * 0.2;
    int c = classify(fx, fy, fz);
    if (c == candidate) stable++; else candidate = c, stable = 0;
    if (c >= 0 && c != current && stable >= STABLE) apply(c);
}
static void on_term(int sig) {                          // 保留当前旋转与通知状态，让会话切换/重启无缝衔接
    (void)sig;
    _exit(0);
}
int main(void) {
    void *sky = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_NOW);
    set_rotation = sky ? dlsym(sky, "SLSSetDisplayRotation") : NULL;
    if (!set_rotation) { fprintf(stderr, "no SLSSetDisplayRotation\n"); return 1; }
    notify_register_check(NOTE, &token);
    signal(SIGTERM, on_term);
    sync_from_display();                                // 立即同步当前真实屏幕角度给触摸插件（含开机持久化旋转）
    CGDisplayRegisterReconfigurationCallback(on_reconfig, NULL);
    CFRunLoopTimerRef poll = CFRunLoopTimerCreate(kCFAllocatorDefault, CFAbsoluteTimeGetCurrent() + 2.0,
                                                  2.0, 0, 0, on_poll, NULL);
    CFRunLoopAddTimer(CFRunLoopGetCurrent(), poll, kCFRunLoopDefaultMode);
    ClientRef c = IOHIDEventSystemClientCreateWithType(kCFAllocatorDefault, 1, NULL);
    int page = 0xff00, use = 3;
    CFNumberRef p = CFNumberCreate(0, kCFNumberIntType, &page), u = CFNumberCreate(0, kCFNumberIntType, &use);
    const void *k[2] = {CFSTR("PrimaryUsagePage"), CFSTR("PrimaryUsage")}, *v[2] = {p, u};
    IOHIDEventSystemClientSetMatching(c, CFDictionaryCreate(0, k, v, 2, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks));
    CFArrayRef a = IOHIDEventSystemClientCopyServices(c);
    int interval = 50000; CFNumberRef iv = CFNumberCreate(0, kCFNumberIntType, &interval);
    for (long i = 0; a && i < CFArrayGetCount(a); i++)
        IOHIDServiceClientSetProperty((ServiceRef)CFArrayGetValueAtIndex(a, i), CFSTR("ReportInterval"), iv);
    IOHIDEventSystemClientScheduleWithRunLoop(c, CFRunLoopGetCurrent(), kCFRunLoopDefaultMode);
    IOHIDEventSystemClientRegisterEventCallback(c, on_event, NULL, NULL);
    CFRunLoopRun();
    return 0;
}
