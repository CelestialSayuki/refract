// 屏幕键盘区域：把键盘面板和浮动按钮的位置发给触摸插件（patches/device/t7001/macos12/rootfs/touch/touch_plugin.c）。
// 插件在这些区域里按下即按左键（区域外是"抬手才点、长按右键"），键盘才能按下高亮、按住连发，浮动按钮才能跟手拖。
#import "osk.h"
#include <notify.h>

// 协议（插件一侧见 touch_plugin.c 的"屏幕键盘区域"）：每个区域一个 Darwin 通知名，notify_set_state 写 64 位状态再
// notify_post。状态 = x << 48 | y << 32 | 宽 << 16 | 高，四个数都是主屏（NSScreen.screens[0]，菜单栏所在、触摸屏
// 就是它）上的归一化坐标 × 65535，左上角原点、界面当前方向：即插件发绝对指针用的空间。0 = 不显示。
// AppKit 全局坐标是主屏左下角原点、y 向上，所以 y = (主屏 maxY − 区域 maxY) / 主屏高。转屏 90°/270° 后 NSScreen 的
// 宽高跟着换、键盘重新布局后重发；180° 翻转时 AppKit 坐标和插件坐标一起翻，归一化值不变。
// 写 0 的时机：区域隐藏；转屏中（插件此时也丢弃触摸）；转屏后屏幕宽高还没跟上新方向（还没收到屏幕参数变化，
// 等 fit 重发）；本会话不在控制台（快速用户切换）；退出。
// 同一个名字可能有两个会话的键盘（登录窗口和桌面交接、快速用户切换）：退出/让出控制台时只清自己写的值，
// 拿到控制台时强制重写一遍，登录窗口和设置助理阶段每 2 秒核对一次（notify_get_state 是一次 IPC，桌面上不轮询）。
#define ROTATION_NOTE "com.refract.display-rotation"     // refract-rotate 发布，格式见 rotate.c
#define ROTATION_VALID (1ULL << 16)
#define ROTATION_BUSY (1ULL << 17)
#define ROTATION_BUSY_TIMEOUT 3.0       // 秒：同插件的 BUSY_TIMEOUT，转屏代理崩溃时"转屏中"不会一直不清
static const char *const kRegionNotes[OSKRegionCount] = {"com.refract.osk.region.keyboard",
                                                         "com.refract.osk.region.button"};
static NSRect gRegionFrame[OSKRegionCount];
static uint64_t gRegionPublished[OSKRegionCount];   // 本进程最后写进去的值
static int gRegionToken[OSKRegionCount] = {-1, -1};
#define ROTATION_QUIET 1.0              // 秒：转屏收尾（遮罩淡出、各应用重新布局）还要这么久，OSKRotationSettling 仍算在转
static uint64_t gRotationState;
static BOOL gRotationBusy, gSessionInactive, gRegionsStopped;
static CFAbsoluteTime gRotationSettledAt;   // 最近一次"转屏中"清掉的时刻
static CFAbsoluteTime gRotationChangedAt;   // 最近一次收到转屏状态变化的时刻
#define ROTATION_MISMATCH_MAX 5.0   // 秒：转屏代理的角度与屏幕宽高对不上超过这么久，就不再等（见 screenMatchesRotation）

// 转屏 90°/270° 后插件马上按新方向映射，NSScreen 却要等屏幕参数变化通知才换宽高：对不上时先不发。
// 只在转屏状态刚变过的几秒内这样等：插件以 WindowServer 的方向为准，代理发布的角度偶尔会和它不一致（插件会记日志），
// 一直不一致时仍以 NSScreen 为准照发，否则键盘区域会一直是 0
static BOOL screenMatchesRotation(NSRect screen) {
    if (CFAbsoluteTimeGetCurrent() - gRotationChangedAt > ROTATION_MISMATCH_MAX) return YES;
    int angle = (int)(gRotationState & 0xFFFF);
    if (!(gRotationState & ROTATION_VALID) || angle >= 360 || angle % 90) return YES;
    int r = (360 - angle) % 360;            // 插件的 R：90/270 时屏幕是横的（touch_plugin.c 的 screen_size）
    BOOL wide = r == 90 || r == 270;
    return NSWidth(screen) == NSHeight(screen) || wide == (NSWidth(screen) > NSHeight(screen));
}

static uint64_t packRegion(NSRect frame) {
    NSRect screen = NSScreen.screens.firstObject.frame;
    if (gRotationBusy || NSIsEmptyRect(frame) || NSIsEmptyRect(screen) || !screenMatchesRotation(screen)) return 0;
    NSRect r = NSIntersectionRect(frame, screen);
    if (NSIsEmptyRect(r)) return 0;
    double x0 = (NSMinX(r) - NSMinX(screen)) / NSWidth(screen), x1 = (NSMaxX(r) - NSMinX(screen)) / NSWidth(screen);
    double y0 = (NSMaxY(screen) - NSMaxY(r)) / NSHeight(screen), y1 = (NSMaxY(screen) - NSMinY(r)) / NSHeight(screen);
    // 往外取整（最多大 1/65535，约 0.03 像素），边上的触摸不会因为舍入落到区域外
    uint64_t qx0 = (uint64_t)floor(fmin(fmax(x0, 0), 1) * 65535), qy0 = (uint64_t)floor(fmin(fmax(y0, 0), 1) * 65535);
    uint64_t qx1 = (uint64_t)ceil(fmin(fmax(x1, 0), 1) * 65535), qy1 = (uint64_t)ceil(fmin(fmax(y1, 0), 1) * 65535);
    uint64_t w = qx1 > qx0 ? qx1 - qx0 : 1, h = qy1 > qy0 ? qy1 - qy0 : 1;
    return qx0 << 48 | qy0 << 32 | w << 16 | h;
}

static BOOL regionToken(int i) {
    if (gRegionToken[i] >= 0) return YES;
    if (notify_register_check(kRegionNotes[i], &gRegionToken[i]) == NOTIFY_STATUS_OK) return YES;
    gRegionToken[i] = -1;
    return NO;
}

// verify：不信本地缓存，读回通知状态核对（别的会话的键盘可能写过）
static void publishRegion(int i, BOOL verify) {
    if (gSessionInactive || gRegionsStopped || !regionToken(i)) return;    // 不在控制台：区域归在控制台的那个会话
    uint64_t value = packRegion(gRegionFrame[i]), current = 0;
    if (verify ? (notify_get_state(gRegionToken[i], &current) == NOTIFY_STATUS_OK && current == value)
               : value == gRegionPublished[i]) {
        gRegionPublished[i] = value;
        return;
    }
    notify_set_state(gRegionToken[i], value);
    notify_post(kRegionNotes[i]);
    gRegionPublished[i] = value;
}

static void clearRegionIfMine(int i) {
    uint64_t current = 0;
    if (gRegionToken[i] >= 0 && gRegionPublished[i] &&
        notify_get_state(gRegionToken[i], &current) == NOTIFY_STATUS_OK && current == gRegionPublished[i]) {
        notify_set_state(gRegionToken[i], 0);
        notify_post(kRegionNotes[i]);
    }
    gRegionPublished[i] = 0;
}

void OSKSetRegion(OSKRegion region, NSRect frame) {
    if (region < 0 || region >= OSKRegionCount) return;
    gRegionFrame[region] = frame;
    publishRegion(region, NO);
}

void OSKRegionsRefresh(BOOL force) {
    for (int i = 0; i < OSKRegionCount; i++) publishRegion(i, force);
}

void OSKRegionsClear(void) {
    gRegionsStopped = YES;
    for (int i = 0; i < OSKRegionCount; i++) clearRegionIfMine(i);
}

BOOL OSKRotationSettling(void) {
    return gRotationBusy || CFAbsoluteTimeGetCurrent() - gRotationSettledAt < ROTATION_QUIET;
}

static void rotationChanged(int token) {
    uint64_t state = 0;
    if (notify_get_state(token, &state) != NOTIFY_STATUS_OK) return;
    BOOL wasBusy = gRotationBusy;
    if (state != gRotationState) {
        gRotationChangedAt = CFAbsoluteTimeGetCurrent();
        // 等过了宽高核对的时限再重算一次：那时还没对上的也按 NSScreen 发出去
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)((ROTATION_MISMATCH_MAX + 0.1) * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{ OSKRegionsRefresh(NO); });
    }
    gRotationState = state;
    gRotationBusy = (state & ROTATION_VALID) && (state & ROTATION_BUSY);
    if (wasBusy && !gRotationBusy) gRotationSettledAt = CFAbsoluteTimeGetCurrent();
    if (gRotationBusy) {
        uint64_t busyState = state;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(ROTATION_BUSY_TIMEOUT * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{
            if (!gRotationBusy || gRotationState != busyState) return;      // 已经清了，或者又来了新的一次
            gRotationBusy = NO;
            gRotationSettledAt = CFAbsoluteTimeGetCurrent();
            OSKRegionsRefresh(NO);
        });
    }
    OSKRegionsRefresh(NO);
}

void OSKRegionsStart(void) {
    int token;
    if (notify_register_dispatch(ROTATION_NOTE, &token, dispatch_get_main_queue(), ^(int t) { rotationChanged(t); }) ==
        NOTIFY_STATUS_OK)
        rotationChanged(token);         // 转屏代理已经发布过的状态
    NSNotificationCenter *wc = NSWorkspace.sharedWorkspace.notificationCenter;
    [wc addObserverForName:NSWorkspaceSessionDidResignActiveNotification object:nil queue:nil
                usingBlock:^(NSNotification *n __unused) {
        for (int i = 0; i < OSKRegionCount; i++) clearRegionIfMine(i);
        gSessionInactive = YES;
    }];
    [wc addObserverForName:NSWorkspaceSessionDidBecomeActiveNotification object:nil queue:nil
                usingBlock:^(NSNotification *n __unused) {
        gSessionInactive = NO;
        OSKRegionsRefresh(YES);
        // 让出控制台的会话可能晚一点才清"自己的"值（两边区域相同时会清掉我们的）：过一秒再核对一次
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            OSKRegionsRefresh(YES);
        });
    }];
}
