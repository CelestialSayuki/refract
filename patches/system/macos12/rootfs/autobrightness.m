// refract-autobrightnessd：亮度下限（LaunchAgent，LoginWindow 与 Aqua 会话各一个）。自动亮度用系统自带的。
//
// macOS 的亮度滑块拉到 0 时 CoreBrightness 会把背光关掉（Mac 上就是这样），iPad 没有亮度键，
// 屏幕黑了就看不见滑块、找不回来。监听 DisplayServices 的亮度变化通知（事件驱动），低于下限就拉回：
// - 有 DisplayServicesGet/SetLinearBrightness（线性亮度，按亮度比例）时，下限 = FloorNits / 最大 nits，
//   最大 nits 取设备树 /backlight 的 LmaxProduct（16.16，J81 为 400 nits；LminProduct 为 4 nits）；
// - 滑块值另有 FloorSlider 下限（有线性接口时 0.01，只为不落到正 0；没有时默认 0.05）。
// - 没有亮度变化通知接口时退回每 2 秒查一次（容差 1 秒，系统可合并唤醒），并写日志。
// - 下限检查从不因为"刚是自己设的"而跳过（用户照样能马上再拖到 0）；只是两次拉回至少隔
//   FLOOR_RETRY（CoreBrightness 渐变途中的读数不会引来连发），被限速的那次和拉回后 SETTLE 各有定时器补查；
// - 下限按 float 存、按 float 比较并留 FLOOR_EPS 容差（亮度接口按 float 存取，(float)0.01 < 0.01，按 double
//   比较会永远"低于下限"而无限拉回）；读数已贴近下限却仍判低（量化）时，连续拉回的间隔翻倍到 FLOOR_BACKOFF_MAX；
//   拉回日志 FLOOR_LOG_GAP 秒内只记一条；
// - 暂停（系统睡眠）或显示器睡眠时不拉；唤醒后 WAKE_QUIET 内系统在恢复亮度，等它结束再补查；
//   唤醒通知顺序不巧时暂停可能解除不了：亮度变化或补查定时器触发时，屏幕亮着且系统不在睡眠过程中就自动按唤醒处理；
// - 系统在睡眠前把屏幕变暗时也不拉：此时用户已 IDLE_DIM 秒没有任何输入（拖滑块、按键都会有输入），
//   先定时复查（DIM_POLL 起，推迟越久间隔越长，翻倍到 DIM_POLL_MAX；两次复查之间有过输入就从 DIM_POLL 重来），
//   等用户重新操作、再过 RESTORE_GRACE 系统仍没把亮度恢复到下限以上时才拉回。
// 偏好（CFPreferences，域 com.refract.autobrightness；sudo defaults write /Library/Preferences/com.refract.autobrightness …）：
//   FloorNits（默认 4，与面板 DT 的最低亮度一致）、FloorSlider。
// 编译：clang -arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -fobjc-arc
#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#import <IOKit/IOKitLib.h>
#include <dlfcn.h>
#include <math.h>
#include <os/log.h>

#define PREF_DOMAIN CFSTR("com.refract.autobrightness")
// 秒：两次拉回下限的最短间隔；唤醒后系统恢复亮度的时间；多久没有输入算系统变暗；变暗期间的复查间隔；
// 变暗后用户重新操作、等系统恢复亮度的时间；拉回后多久再确认一次
static const double FLOOR_RETRY = 0.2, WAKE_QUIET = 2.0, IDLE_DIM = 10.0, DIM_POLL = 1.0, RESTORE_GRACE = 1.0;
static const double SETTLE = 1.5;
// 秒：变暗期间复查间隔的上限；读数贴近下限仍判低时拉回间隔的上限；拉回日志的最短间隔；
// 收到系统将睡眠后多久仍没睡着（或 DidWake 丢了）就不再当作"正在睡"
static const double DIM_POLL_MAX = 30.0, FLOOR_BACKOFF_MAX = 30.0, FLOOR_LOG_GAP = 10.0, SLEEP_STALE = 10.0;
static const float FLOOR_EPS = 1e-4f;                   // 与下限比较的容差（亮度值按 float 存取）

static int (*ds_get)(CGDirectDisplayID, float *);
static int (*ds_set)(CGDirectDisplayID, float);
static int (*ds_get_linear)(CGDirectDisplayID, float *);
static int (*ds_set_linear)(CGDirectDisplayID, float);
static int (*ds_register)(CGDirectDisplayID, const void *, CFNotificationCallback);

static os_log_t logger;
static CGDirectDisplayID display;
static float floor_slider, floor_linear;                // floor_linear 为 0 表示不按线性亮度设下限；与读数同为 float
static BOOL paused;
static double quiet_until;                              // 唤醒后系统恢复亮度的时段
static double floor_pulled_at = -1e9;                   // 上次拉回下限的时刻
static int near_pulls;                                  // 连续几次拉回时读数已贴近下限（量化/舍入，拉了多半也不会再高）
static double floor_log_at;                             // 下一条拉回日志最早的时刻
static unsigned floor_log_skipped;                      // 限速期间没记的拉回次数
static BOOL dim_deferred;                               // 低于下限但判定为系统变暗，正等用户重新操作
static double dim_since;                                // 本轮变暗推迟（退避）的起点
static double dim_idle_seen;                            // 上次复查时的空闲秒数：这次更小说明中间有过输入
static double sleep_at;                                 // 收到系统将睡眠的时刻，0 = 醒着（DidWake 清零）
static CFRunLoopTimerRef recheck_timer;                 // 补查下限的一次性定时器（反复改触发时刻）
static double recheck_at;                               // 已排的补查时刻，0 = 没排

static double now(void) { return CFAbsoluteTimeGetCurrent(); }

static double clamp(double v, double lo, double hi) { return v < lo ? lo : v > hi ? hi : v; }

static double pref_double(CFStringRef key, double fallback) {
    CFPropertyListRef v = CFPreferencesCopyAppValue(key, PREF_DOMAIN);
    double out = fallback;
    if (v && CFGetTypeID(v) == CFNumberGetTypeID()) CFNumberGetValue(v, kCFNumberDoubleType, &out);
    if (v) CFRelease(v);
    return out;
}

// 设备树 /backlight 的 16.16 nits 属性（LmaxProduct / LminProduct）
static double dt_nits(const char *key, double fallback) {
    io_registry_entry_t entry = IORegistryEntryFromPath(kIOMainPortDefault, "IODeviceTree:/backlight");
    if (!entry) return fallback;
    CFStringRef name = CFStringCreateWithCString(NULL, key, kCFStringEncodingUTF8);
    CFTypeRef v = IORegistryEntryCreateCFProperty(entry, name, NULL, 0);
    double out = fallback;
    if (v && CFGetTypeID(v) == CFDataGetTypeID() && CFDataGetLength(v) >= 4) {
        uint32_t raw;
        memcpy(&raw, CFDataGetBytePtr(v), 4);
        if (raw) out = raw / 65536.0;
    }
    if (v) CFRelease(v);
    CFRelease(name);
    IOObjectRelease(entry);
    return out;
}

// 排一次下限补查；已排了更早的就不动（那次补查会按需要再排）
static void arm_recheck(double at) {
    if (recheck_at > 0 && recheck_at <= at) return;
    recheck_at = at;
    CFRunLoopTimerSetNextFireDate(recheck_timer, at);
}

// 用户多久没有任何输入（触摸、按键；含屏幕键盘 CGEventPost 的事件）
static double idle_seconds(void) {
    return CGEventSourceSecondsSinceLastEventType(kCGEventSourceStateCombinedSessionState, kCGAnyInputEventType);
}

static BOOL display_off(void) { return paused || CGDisplayIsAsleep(display); }

// 低于下限就拉回。
// 熄屏/暂停时不拉（唤醒时 pause_all 排补查）；"刚是自己设的"不是跳过的理由。
static void enforce_floor(void) {
    if (display_off()) return;
    float slider = 1, linear = 1;
    if (ds_get(display, &slider) != 0) return;
    // 全程 float 比较并留 FLOOR_EPS：设成下限后读回的值正好等于（或舍入到略低于）下限，要算"到了"
    BOOL linear_low = floor_linear > 0 && ds_get_linear && ds_set_linear && ds_get_linear(display, &linear) == 0 &&
                      linear < floor_linear - FLOOR_EPS;
    if (!linear_low && slider >= floor_slider - FLOOR_EPS) {
        dim_deferred = NO;
        near_pulls = 0;
        return;
    }
    double t = now();
    if (t < quiet_until) {                              // 唤醒后系统正在恢复亮度：等它恢复完再看
        arm_recheck(quiet_until);
        return;
    }
    double idle = idle_seconds();
    if (idle >= IDLE_DIM) {                             // 用户好一阵没操作：是系统在睡眠前变暗，不是用户拖的
        if (!dim_deferred) os_log(logger, "亮度低于下限，但用户 %.0f 秒没有操作（系统变暗），暂不拉回", IDLE_DIM);
        // 退避：复查间隔 = 已推迟的时长，夹在 [DIM_POLL, DIM_POLL_MAX]，即 1、1、2、4…30 秒；按时长算而不是按次数，
        // 期间的亮度变化通知再多也不会把间隔顶上去。刚开始推迟、或上次复查后有过输入（空闲秒数变小）就从头来
        if (!dim_deferred || idle < dim_idle_seen) dim_since = t;
        dim_idle_seen = idle;
        dim_deferred = YES;
        arm_recheck(t + fmin(fmax(t - dim_since, DIM_POLL), DIM_POLL_MAX));
        return;
    }
    if (dim_deferred) {                                 // 变暗后用户刚操作：系统会自己恢复亮度，给它一点时间
        dim_deferred = NO;                              // （恢复期间同唤醒后：不拉下限）
        quiet_until = t + RESTORE_GRACE;
        arm_recheck(quiet_until);
        return;
    }
    // 读数离下限不到一半（如拖到 0，屏幕可能已黑）：每次都按 FLOOR_RETRY 拉；已贴近下限却仍判低（背光量化等，
    // 拉了多半也不会再高）：连续拉回的间隔翻倍，最长 FLOOR_BACKOFF_MAX，不再每零点几秒设一次
    BOOL almost = linear_low ? linear >= floor_linear * 0.5f : slider >= floor_slider * 0.5f;
    double gap = almost && near_pulls > 0 ? fmin(ldexp(FLOOR_RETRY, near_pulls), FLOOR_BACKOFF_MAX) : FLOOR_RETRY;
    if (t < floor_pulled_at + gap) {                    // 刚拉过（渐变途中的读数）：到点再查，不连发
        arm_recheck(floor_pulled_at + gap);
        return;
    }
    floor_pulled_at = t;
    near_pulls = almost ? (near_pulls < 16 ? near_pulls + 1 : near_pulls) : 0;
    arm_recheck(t + SETTLE);
    if (linear_low) ds_set_linear(display, floor_linear);
    else ds_set(display, floor_slider);
    if (t >= floor_log_at) {                            // 日志限速：FLOOR_LOG_GAP 秒内只记一条，带上期间没记的次数
        floor_log_at = t + FLOOR_LOG_GAP;
        if (linear_low)
            os_log(logger, "亮度低于下限（线性 %.4f < %.4f），已拉回（此前 %u 次未记）", linear, floor_linear,
                   floor_log_skipped);
        else
            os_log(logger, "亮度低于下限（滑块 %.3f < %.3f），已拉回（此前 %u 次未记）", slider, floor_slider,
                   floor_log_skipped);
        floor_log_skipped = 0;
    } else {
        floor_log_skipped++;
    }
}

static void pause_all(BOOL pause);

// 暂停的自愈：暂停只靠唤醒通知解除（ScreensDidWake，或 DidWake 时屏幕已亮），通知顺序不巧时会一直停在暂停，
// 下限永久失效（屏幕可能黑掉找不回来）。亮度变化或补查定时器触发时，屏幕亮着、系统又不在睡眠过程中，就按唤醒
// 处理（同样先等 WAKE_QUIET 让系统恢复亮度）。收到 WillSleep 后 SLEEP_STALE 秒内算正在睡：排一次补查到期再看。
static void heal_pause(void) {
    if (!paused || CGDisplayIsAsleep(display)) return;
    if (sleep_at > 0 && now() < sleep_at + SLEEP_STALE) {
        arm_recheck(sleep_at + SLEEP_STALE);
        return;
    }
    os_log(logger, "暂停中但屏幕亮着（唤醒通知丢了或顺序不对），恢复下限检查");
    sleep_at = 0;
    pause_all(NO);
}

static void on_recheck(CFRunLoopTimerRef timer, void *info) {
    (void)timer; (void)info;
    recheck_at = 0;
    heal_pause();
    enforce_floor();
    if (recheck_at == 0 && !display_off() && quiet_until > now()) arm_recheck(quiet_until);   // 被更早的补查顶掉的，补排回来
}

static void on_brightness_changed(void) {
    heal_pause();                                       // 屏幕亮着却还在暂停：自愈（之后 WAKE_QUIET 内由补查接手）
    enforce_floor();
}

static void ds_callback(CFNotificationCenterRef c, void *o, CFNotificationName n, const void *obj, CFDictionaryRef info) {
    (void)c; (void)o; (void)n; (void)obj; (void)info;
    on_brightness_changed();
}

static void poll_floor(CFRunLoopTimerRef timer, void *info) {
    (void)timer; (void)info;
    on_brightness_changed();
}

static void pause_all(BOOL pause) {
    paused = pause;
    if (!pause) {                                       // 唤醒：等系统把亮度恢复完再查下限
        dim_deferred = NO;
        quiet_until = now() + WAKE_QUIET;
        arm_recheck(quiet_until);
    }
}

int main(void) {
    @autoreleasepool {
        logger = os_log_create("com.refract.autobrightness", "brightness");
        void *ds = dlopen("/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices", RTLD_NOW);
        ds_get = ds ? dlsym(ds, "DisplayServicesGetBrightness") : NULL;
        ds_set = ds ? dlsym(ds, "DisplayServicesSetBrightness") : NULL;
        if (!ds_get || !ds_set) {
            os_log_error(logger, "没有 DisplayServices 亮度接口，退出");
            return 0;                                   // 退出码 0：launchd 不再拉起
        }
        ds_get_linear = dlsym(ds, "DisplayServicesGetLinearBrightness");
        ds_set_linear = dlsym(ds, "DisplayServicesSetLinearBrightness");
        ds_register = dlsym(ds, "DisplayServicesRegisterForBrightnessChangeNotifications");
        display = CGMainDisplayID();
        // 补查定时器：重复间隔取极大值当一次性定时器反复用（一次性的 CFRunLoopTimer 触发后会失效）
        recheck_timer = CFRunLoopTimerCreate(NULL, now() + 1e9, 1e9, 0, 0, on_recheck, NULL);
        CFRunLoopTimerSetTolerance(recheck_timer, 0.05);
        CFRunLoopAddTimer(CFRunLoopGetMain(), recheck_timer, kCFRunLoopCommonModes);

        double max_nits = dt_nits("LmaxProduct", 400), floor_nits = pref_double(CFSTR("FloorNits"), 4);
        BOOL linear = ds_get_linear && ds_set_linear && floor_nits > 0;
        // 下限存成 float：与亮度接口的存取精度一致，设下去、读回来、再比较都是同一个值
        floor_linear = linear ? (float)clamp(floor_nits / max_nits, 0, 0.5) : 0;
        floor_slider = (float)clamp(pref_double(CFSTR("FloorSlider"), linear ? 0.01 : 0.05), 0.0, 0.5);
        os_log(logger, "下限：%.1f nits / 最大 %.0f nits（线性 %.4f%{public}s），滑块 %.3f", floor_nits, max_nits,
               floor_linear, linear ? "" : "，无线性接口", floor_slider);

        enforce_floor();
        if (ds_register) {
            ds_register(display, (const void *)(uintptr_t)display, ds_callback);
        } else {
            os_log(logger, "没有亮度变化通知接口，退回每 2 秒检查一次下限");
            CFRunLoopTimerRef t = CFRunLoopTimerCreate(NULL, now() + 2, 2, 0, 0, poll_floor, NULL);
            CFRunLoopTimerSetTolerance(t, 1);
            CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes);
        }

        NSNotificationCenter *ws = [[NSWorkspace sharedWorkspace] notificationCenter];
        [ws addObserverForName:NSWorkspaceWillSleepNotification object:nil queue:nil
                    usingBlock:^(NSNotification *n) { (void)n; sleep_at = now(); pause_all(YES); }];
        [ws addObserverForName:NSWorkspaceScreensDidSleepNotification object:nil queue:nil
                    usingBlock:^(NSNotification *n) { (void)n; pause_all(YES); }];
        // DidWake 时屏幕还没亮就先不解除，等 ScreensDidWake；那条没来也有 heal_pause 兜底
        [ws addObserverForName:NSWorkspaceDidWakeNotification object:nil queue:nil
                    usingBlock:^(NSNotification *n) {
                        (void)n;
                        sleep_at = 0;
                        if (!CGDisplayIsAsleep(display)) pause_all(NO);
                    }];
        [ws addObserverForName:NSWorkspaceScreensDidWakeNotification object:nil queue:nil
                    usingBlock:^(NSNotification *n) { (void)n; pause_all(NO); }];
        CFRunLoopRun();
    }
    return 0;
}
