// 自动旋转代理（LaunchAgent，登录用户会话里跑）：读 Oscar 加速度计，判定界面方向，用 SkyLight 转屏，
// 并把角度写进 Darwin 通知 com.refract.display-rotation 的状态，触摸插件（touch_plugin.c）据此换算触摸坐标。
// R = SkyLight 内部角度：0 竖屏 Home 在下，90 横屏 Home 在左（开机默认），180 竖屏倒置，270 横屏 Home 在右。
// 通知里放的是 DT /chosen display-rotation 风格的值 (360-R)%360（开机默认 R=90 对应 DT 的 270），插件按 (360-值)%360 取触摸角度，即 R。
// SkyLight 的对外角度 = R - 90（native_rotation.py 把横屏当 0°）。加速度计约定同 iOS：读数是设备坐标里"向下"的方向，
// x 右、y 上、z 出屏；上机实测四个姿势与下面的判定一致。
#include <CoreFoundation/CoreFoundation.h>
#include <CoreGraphics/CoreGraphics.h>
#include <dlfcn.h>
#include <math.h>
#include <notify.h>
#include <signal.h>
#include <stdio.h>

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
enum { BOOT_R = 90, ACCEL = 13, STABLE = 12 };          // 50 ms × 12 ≈ 0.6 s 稳定才转
static int (*set_rotation)(uint32_t display, int rotation);
static int current = -1, candidate = -1, stable, token;
static double fx, fy, fz;

static int classify(double x, double y, double z) {     // 平放或倾斜不够：-1（保持当前方向）
    if (fabs(z) > 0.85) return -1;
    if (fabs(x) > fabs(y)) return fabs(x) < 0.6 ? -1 : (x > 0 ? 90 : 270);
    return fabs(y) < 0.6 ? -1 : (y < 0 ? 0 : 180);
}
static void apply(int r) {
    int rc = set_rotation(CGMainDisplayID(), (r + 270) % 360);
    if (rc == 0) {
        notify_set_state(token, (1 << 16) | ((360 - r) % 360));
        notify_post(NOTE);
        current = r;
    }
    fprintf(stderr, "rotate R=%d rc=%d\n", r, rc);
}
static void on_event(void *t, void *r, void *s, EventRef e) {
    if (IOHIDEventGetType(e) != ACCEL) return;
    fx += (IOHIDEventGetFloatValue(e, ACCEL << 16) - fx) * 0.2;
    fy += (IOHIDEventGetFloatValue(e, (ACCEL << 16) | 1) - fy) * 0.2;
    fz += (IOHIDEventGetFloatValue(e, (ACCEL << 16) | 2) - fz) * 0.2;
    int c = classify(fx, fy, fz);
    if (c == candidate) stable++; else candidate = c, stable = 0;
    if (c >= 0 && c != current && stable >= STABLE) apply(c);
}
static void on_term(int sig) {                          // 退出时回开机默认，下次登录窗口/触摸与 DT 一致
    set_rotation(CGMainDisplayID(), (BOOT_R + 270) % 360);
    notify_set_state(token, 0);
    notify_post(NOTE);
    _exit(0);
}
int main(void) {
    void *sky = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_NOW);
    set_rotation = sky ? dlsym(sky, "SLSSetDisplayRotation") : NULL;
    if (!set_rotation) { fprintf(stderr, "no SLSSetDisplayRotation\n"); return 1; }
    notify_register_check(NOTE, &token);
    signal(SIGTERM, on_term);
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
    apply(BOOT_R);                                      // 先复位到开机默认，屏幕与触摸一致
    CFRunLoopRun();
    return 0;
}
