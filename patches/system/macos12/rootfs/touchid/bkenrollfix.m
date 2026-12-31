// bkenrollfix.dylib：注入 TouchID.prefPane 和设置助理的 mbuseragent。录入时的凭证由 enrolltoken.m 在 biometrickitd 里换。
//   mbuseragent：iCloud 静默重登时留住第一次登录的凭证（见 hook_silentReauth）。
//   TouchID.prefPane：安装时没开 kbtoken（双系统默认不开，见 touchid_enroll.py）时，设备包没有口令，SEP 不发解锁令牌，
//   指纹能录入但锁屏/登录窗口只会提示输入密码。面板本身看不出这一点，所以第一次打开面板时弹一个说明
//   （可勾"不再提示"）：交换面板主类的 -didSelect。
#import <AppKit/AppKit.h>
#import <objc/runtime.h>
#import <objc/message.h>
#include <fcntl.h>
#include <mach-o/dyld.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static const char *const kKbtokenAllow = "/usr/libexec/refract-kbtoken.allow";   // 与 kbtoken.c 的 ALLOW_FILE 一致
static NSString *const kNoticeDomain = @"com.refract.touchid";
static NSString *const kNoticeSuppressed = @"UnlockUnavailableNoticeSuppressed";

// 日志：/private/var/tmp 是全局可写的粘滞目录，别人可以预先放一个同名符号链接/文件。
// 所以用 O_NOFOLLOW 打开（不带 O_TRUNC），确认是属于当前用户、无硬链接的普通文件后才截断/写入；
// 不对就只打 stderr。
// 按用户分文件：设置助理（_mbsetupuser）先建的文件，后面登录的用户写不了。

static void bkfix_write(NSString *s, BOOL truncate) {
    NSString *line = [NSString stringWithFormat:@"[bkenrollfix] %@\n", s];
    const char *bytes = line.UTF8String;
    fputs(bytes, stderr);
    char path[64];
    snprintf(path, sizeof path, "/private/var/tmp/bkenrollfix.%u.log", getuid());
    int fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
    if (fd < 0) return;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != getuid() || st.st_nlink != 1) {
        close(fd);
        return;
    }
    if (truncate && ftruncate(fd, 0) != 0) {
        close(fd);
        return;
    }
    size_t n = strlen(bytes);
    while (n) {
        ssize_t w = write(fd, bytes, n);
        if (w <= 0) break;
        bytes += w;
        n -= (size_t)w;
    }
    close(fd);
}
static void bkfix_log(NSString *s) { bkfix_write(s, YES); }
static void bkfix_append(NSString *s) { bkfix_write(s, NO); }

// 安全调 [obj sel]（无参、返回 id），不响应则 nil
static id msg0(id obj, SEL sel) {
    if (obj && [obj respondsToSelector:sel])
        return ((id(*)(id,SEL))objc_msgSend)(obj, sel);
    return nil;
}

static IMP orig_silentReauth = NULL;

// 设置助理替新用户再登一次 iCloud 前，mbuseragent 会用密码静默重登。这样换来的凭证（AKPassword）没有经过验证码，
// 登 iCloud 时服务器回 401；第一次登录输过验证码的那份还在 authResults 里，换回那一份。其余结果用新的。
static BOOL hook_silentReauth(id self, SEL _cmd, id username, id password, NSDictionary *authResults,
                              NSDictionary *__autoreleasing *updated) {
    BOOL ok = ((BOOL(*)(id,SEL,id,id,id,NSDictionary *__autoreleasing *))orig_silentReauth)(
        self, _cmd, username, password, authResults, updated);
    id first = authResults[@"AKPassword"];
    bkfix_append([NSString stringWithFormat:@"静默重登%@，第一次的凭证%@", ok ? @"成功" : @"失败", first ? @"在" : @"不在"]);
    if (ok && first && updated && *updated) {
        NSMutableDictionary *merged = [*updated mutableCopy];
        merged[@"AKPassword"] = first;
        *updated = merged;
    }
    return ok;
}

// 类在本进程里就交换，返回是否找到
static BOOL hook_method(const char *cls, NSString *name, IMP hook, IMP *orig) {
    Method m = class_getInstanceMethod(objc_getClass(cls), NSSelectorFromString(name));
    if (!m) return NO;
    *orig = method_setImplementation(m, hook);
    bkfix_append([NSString stringWithFormat:@"已交换 -[%s %@]", cls, name]);
    return YES;
}

// ---- 面板说明：kbtoken 没开时 Touch ID 解锁不可用 ----

static void show_unlock_notice(id pane) {
    static BOOL shown = NO;                       // 每个进程最多弹一次
    if (shown || access(kKbtokenAllow, F_OK) == 0) return;
    if (CFPreferencesGetAppBooleanValue((__bridge CFStringRef)kNoticeSuppressed,
                                        (__bridge CFStringRef)kNoticeDomain, NULL)) return;
    id view = msg0(pane, NSSelectorFromString(@"mainView"));
    NSWindow *win = [view isKindOfClass:[NSView class]] ? [(NSView *)view window] : nil;
    if (!win) return;
    shown = YES;
    NSAlert *alert = [NSAlert new];
    alert.alertStyle = NSAlertStyleInformational;
    alert.messageText = @"Touch ID 解锁未开启";
    alert.informativeText =
        @"安装时没有开启设备钥匙包口令（refract-kbtoken）：保留原生 iPadOS 的双系统默认不开，"
        @"以免改写共用的 SEP 口令状态，让 iPadOS 的口令和数据失效（refract issue #34）。\n\n"
        @"指纹可以录入，但锁屏和登录窗口会提示输入密码，其他用到 Touch ID 的地方也可能要求输入密码；"
        @"密码始终可用。确认风险后可以用 REFRACT_KBTOKEN_DUALBOOT=1 重新安装来开启。\n\n"
        @"Touch ID unlock is off on this dual-boot install to protect iPadOS data. "
        @"Fingerprints can be enrolled, but unlocking asks for your password.";
    alert.showsSuppressionButton = YES;
    alert.suppressionButton.title = @"不再提示";
    [alert addButtonWithTitle:@"好"];
    __weak NSAlert *weakAlert = alert;
    [alert beginSheetModalForWindow:win completionHandler:^(NSModalResponse r) {
        (void)r;
        if (weakAlert.suppressionButton.state == NSControlStateValueOn) {
            CFPreferencesSetAppValue((__bridge CFStringRef)kNoticeSuppressed, kCFBooleanTrue,
                                     (__bridge CFStringRef)kNoticeDomain);
            CFPreferencesAppSynchronize((__bridge CFStringRef)kNoticeDomain);
        }
    }];
    bkfix_append(@"已提示：Touch ID 解锁未开启");
}

static IMP orig_didSelect = NULL;

static void hook_didSelect(id self, SEL _cmd) {
    if (orig_didSelect) ((void(*)(id,SEL))orig_didSelect)(self, _cmd);
    @try {
        show_unlock_notice(self);
    } @catch (NSException *e) {
        bkfix_append([NSString stringWithFormat:@"面板说明异常 %@", e.reason]);
    }
}

// 在 TouchID 面板的镜像里找 NSPreferencePane 子类（面板主类）
static Class find_pane_class(void) {
    static const char suffix[] = "/TouchID.prefPane/Contents/MacOS/TouchID";
    Class base = objc_getClass("NSPreferencePane");
    if (!base) return nil;
    for (uint32_t i = 0, n = _dyld_image_count(); i < n; i++) {
        const char *name = _dyld_get_image_name(i);
        size_t len = name ? strlen(name) : 0;
        if (len < sizeof suffix - 1 || strcmp(name + len - (sizeof suffix - 1), suffix) != 0) continue;
        unsigned int count = 0;
        const char **names = objc_copyClassNamesForImage(name, &count);
        Class found = nil;
        for (unsigned int k = 0; names && k < count && !found; k++) {
            Class c = objc_getClass(names[k]);
            for (Class s = c ? class_getSuperclass(c) : nil; s; s = class_getSuperclass(s))
                if (s == base) { found = c; break; }
        }
        free(names);
        if (found) return found;
    }
    return nil;
}

// 面板主类没覆盖 didSelect 时只给它自己加一个，不改 NSPreferencePane 基类（影响别的面板）
static void hook_pane_didSelect(void) {
    Class cls = find_pane_class();
    if (!cls) { bkfix_append(@"找不到 TouchID 面板主类，不加说明"); return; }
    SEL sel = NSSelectorFromString(@"didSelect");
    Method m = class_getInstanceMethod(cls, sel);
    if (!m) return;
    IMP cur = method_getImplementation(m);
    if (cur == (IMP)hook_didSelect) return;
    orig_didSelect = cur;
    if (!class_addMethod(cls, sel, (IMP)hook_didSelect, method_getTypeEncoding(m)))
        method_setImplementation(m, (IMP)hook_didSelect);
    bkfix_append([NSString stringWithFormat:@"已交换 -[%@ didSelect]", NSStringFromClass(cls)]);
}

__attribute__((constructor))
static void bkenrollfix_init(void) {
    bkfix_log(@"已加载");
    if (hook_method("AppleIDSignInController", @"performSilentReauthWithUsername:password:authResults:updatedAuthResults:",
                    (IMP)hook_silentReauth, &orig_silentReauth)) return;     // mbuseragent
    @try {
        hook_pane_didSelect();
    } @catch (NSException *e) {
        bkfix_append([NSString stringWithFormat:@"交换 didSelect 异常 %@", e.reason]);
    }
}
