// 关掉最后一个窗口就退出应用（refract-homed 的一部分，默认关）。触摸屏上右键程序坞图标不方便，关了窗口的应用会一直留着。
//
// 事件驱动，不轮询：前台应用切换时，在它身上挂一个 AXObserver（焦点窗口、主窗口变化，和当前窗口的销毁）；收到后隔 SETTLE 秒数一次
// 窗口，共 CHECKS 次（应用忙或刚启动时，第一次可能还数到正在关的窗口、或取不到）。以下都满足才请它正常退出（NSRunningApplication terminate，有没存的文稿照样会问）：
// - 在它前台期间见过至少一个标准窗口（刚启动、只有菜单栏图标的不算）；
// - 辅助功能里一个窗口都没有（最小化的也算有），应用没有隐藏；
// - 窗口服务器里也没有它放在某个桌面空间上的窗口（全屏窗口在别的空间时，辅助功能不一定列出来）；
// - 是普通应用（程序坞里有图标），不是 Finder，也不在 Exclude 里。
// AX 出错（应用忙、没授权）时不当作"没有窗口"。
//
// 偏好（域 com.refract.quitlast；改完 notifyutil -p com.refract.quitlast.config）：Enabled（默认 NO）、Exclude（bundle id 数组）。
// 授权：签名带 kTCCServiceAccessibility（hardware_buttons.py）。
#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#include <notify.h>
#include <os/log.h>
#include "quitlast.h"

#define PREFS CFSTR("com.refract.quitlast")
#define SETTLE 1.0              // 秒：有的应用关一个窗口接着开下一个（欢迎窗口 → 文稿）
#define CHECKS 3
#define RETRY 1.0               // 秒：应用刚启动，AX 还没准备好
#define MAX_RETRIES 8
#define AX_TIMEOUT 0.5f
#define MIN_SIDE 60             // 点：更小的是菜单栏占位、提示之类，不算窗口

extern int CGSMainConnectionID(void);
extern CFArrayRef CGSCopySpacesForWindows(int cid, int mask, CFArrayRef windows);
enum { ALL_SPACES = 7 };

static os_log_t logger;
static BOOL enabled;
static NSRunningApplication *app;       // 观察中的前台应用
static AXObserverRef observer;
static AXUIElementRef element, window;
static BOOL seen;
static int checks;                      // 还要数几次；0 = 没在数
static unsigned generation;             // 换应用加一：过期的重试作废

static void check_soon(void);

static void after(double seconds, dispatch_block_t block) {
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(seconds * NSEC_PER_SEC)), dispatch_get_main_queue(), block);
}

// 标准窗口个数；取不到返回 -1
static long ax_windows(void) {
    CFTypeRef list = NULL;
    AXError err = AXUIElementCopyAttributeValue(element, kAXWindowsAttribute, &list);
    if (err == kAXErrorNoValue) return 0;
    if (err != kAXErrorSuccess || !list) return -1;
    long n = CFGetTypeID(list) == CFArrayGetTypeID() ? CFArrayGetCount(list) : -1;
    CFRelease(list);
    return n;
}

static BOOL on_some_space(pid_t pid) {
    NSArray *all = CFBridgingRelease(CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID));
    if (!all) return YES;
    for (NSDictionary *w in all) {
        if ([w[(id)kCGWindowOwnerPID] intValue] != pid || [w[(id)kCGWindowLayer] intValue] != 0) continue;
        CGRect r = CGRectZero;
        CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)w[(id)kCGWindowBounds], &r);
        if (r.size.width < MIN_SIDE || r.size.height < MIN_SIDE) continue;
        NSArray *spaces = CFBridgingRelease(CGSCopySpacesForWindows(CGSMainConnectionID(), ALL_SPACES,
                                                                    (__bridge CFArrayRef)@[w[(id)kCGWindowNumber]]));
        if (spaces.count) return YES;
    }
    return NO;
}

static void unwatch_window(void) {
    if (!window) return;
    if (observer) AXObserverRemoveNotification(observer, window, kAXUIElementDestroyedNotification);
    CFRelease(window);
    window = NULL;
}

static void unwatch(void) {
    unwatch_window();
    if (observer) {
        CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer), kCFRunLoopDefaultMode);
        CFRelease(observer);
    }
    if (element) CFRelease(element);
    observer = NULL, element = NULL, app = nil, seen = NO;
    generation++;
}

// 有窗口就记下来，并在焦点窗口上挂销毁通知（应用元素上没有这种通知）
static void note_windows(void) {
    if (ax_windows() > 0) seen = YES;
    CFTypeRef w = NULL;
    if (AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute, &w) != kAXErrorSuccess || !w) return;
    if (CFGetTypeID(w) == AXUIElementGetTypeID() && !(window && CFEqual(w, window))) {
        unwatch_window();
        window = (AXUIElementRef)CFRetain(w);
        AXObserverAddNotification(observer, window, kAXUIElementDestroyedNotification, NULL);
    }
    CFRelease(w);
}

static void check(void) {
    if (--checks > 0) after(SETTLE, ^{ check(); });
    if (!enabled || !app || !observer) return;
    note_windows();
    if (!seen || app.terminated || app.hidden || ax_windows() != 0 || on_some_space(app.processIdentifier)) return;
    os_log(logger, "%{public}@ 没有窗口了，请它退出", app.bundleIdentifier);
    seen = NO;                                  // 它可能弹框问要不要存、或者拒绝退出：不反复催
    if (![app terminate]) os_log_error(logger, "%{public}@ 没有接受退出请求", app.bundleIdentifier);
}

static void check_soon(void) {
    BOOL running = checks > 0;
    checks = CHECKS;                            // 正在数就只是重新数满
    if (!running) after(SETTLE, ^{ check(); });
}

static void on_ax(AXObserverRef o, AXUIElementRef e, CFStringRef note, void *ctx) {
    (void)o; (void)ctx;
    if (window && CFEqual(e, window) && CFEqual(note, kAXUIElementDestroyedNotification)) unwatch_window();
    else if (observer) note_windows();
    check_soon();
}

static BOOL excluded(NSRunningApplication *a) {
    NSString *bundle = a.bundleIdentifier;
    if (!bundle || a.activationPolicy != NSApplicationActivationPolicyRegular || [bundle isEqualToString:@"com.apple.finder"]) return YES;
    NSArray *list = CFBridgingRelease(CFPreferencesCopyAppValue(CFSTR("Exclude"), PREFS));
    return [list isKindOfClass:NSArray.class] && [list containsObject:bundle];
}

static void attach(unsigned gen, int tries) {
    if (gen != generation || !app || app.terminated) return;
    AXObserverRef o = NULL;
    AXError err = AXObserverCreate(app.processIdentifier, on_ax, &o);
    if (err == kAXErrorSuccess && o) {
        AXError a = AXObserverAddNotification(o, element, kAXFocusedWindowChangedNotification, NULL);
        AXError b = AXObserverAddNotification(o, element, kAXMainWindowChangedNotification, NULL);
        if (a == kAXErrorSuccess || b == kAXErrorSuccess) {
            observer = o;
            CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(o), kCFRunLoopDefaultMode);
            check_soon();                       // 刚启动的应用这时可能还没有窗口
            return;
        }
        err = a;
        CFRelease(o);
    }
    if (tries < MAX_RETRIES) after(RETRY, ^{ attach(gen, tries + 1); });
    else os_log_error(logger, "%{public}@ 挂不上辅助功能通知（%d）", app.bundleIdentifier, err);
}

static void watch_front(void) {
    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (enabled && front && app && front.processIdentifier == app.processIdentifier) return;
    unwatch();
    if (!enabled || !front || excluded(front)) return;
    app = front;
    element = AXUIElementCreateApplication(front.processIdentifier);
    AXUIElementSetMessagingTimeout(element, AX_TIMEOUT);
    attach(generation, 0);
}

static void read_config(void) {
    CFPreferencesAppSynchronize(PREFS);
    enabled = CFPreferencesGetAppBooleanValue(CFSTR("Enabled"), PREFS, NULL);
    unwatch();
    watch_front();
}

void quitlast_start(void) {
    logger = os_log_create("com.refract.homed", "quitlast");
    NSNotificationCenter *ws = NSWorkspace.sharedWorkspace.notificationCenter;
    for (NSNotificationName name in @[NSWorkspaceDidActivateApplicationNotification, NSWorkspaceDidTerminateApplicationNotification])
        [ws addObserverForName:name object:nil queue:nil usingBlock:^(NSNotification *n) {
            (void)n;
            if (enabled) watch_front();
        }];
    int token;
    notify_register_dispatch("com.refract.quitlast.config", &token, dispatch_get_main_queue(), ^(int t) { (void)t; read_config(); });
    read_config();
}
