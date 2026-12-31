#import "settings.h"
#import "helper.h"
#import <IOKit/pwr_mgt/IOPMLib.h>
#import <Security/Security.h>
#include <notify.h>
#include <spawn.h>
#include <unistd.h>
extern CFDictionaryRef IOPMCopyPMPreferences(void);
NSNotificationName const RChanged = @"RChanged", RFailed = @"RFailed";

NSString *L(NSString *en) { return [NSBundle.mainBundle localizedStringForKey:en value:en table:nil]; }

// 默认值与各程序自己的一致（osk_launcher.m、touch_plugin.c、rotate.c、homed.m、quitlast.m、winbuttons.m）
static NSDictionary *defaults(void) {
    static NSDictionary *d;
    if (!d) d = @{
        @"osk.LauncherMode": @"both", @"osk.ButtonDrag": @"move", @"osk.ButtonScrollSpeed": @1.0, @"osk.Scale": @1,
        @"osk.ButtonWhileKeyboardShown": @YES, @"osk.PasswordKeyboard": @"full",
        @"touch.OneFingerScroll": @NO, @"touch.ScrollSpeed": @0.065, @"touch.Momentum": @YES, @"touch.PinchEnabled": @YES,
        @"touch.LongPressRightClick": @YES, @"winbuttons.Enabled": @YES, @"quitlast.Enabled": @NO,
        @"rotate.AllowPortrait": @NO, @"rotate.FadeEnabled": @YES,
        @"homebutton.SingleAction": @"showdesktop", @"homebutton.DoubleAction": @"missioncontrol",
        @"homebutton.LongAction": @"launchpad", @"homebutton.ComboScreenshot": @YES, @"powerbutton.ShortAction": @"sleep",
        @"power.batt": @2, @"power.ac": @10, @"power.awake": @NO, @"ssh.mode": @"all",
        @"services.NoUpdates": @NO, @"services.FindMy": @YES, @"services.ScreenTime": @YES, @"services.Tips": @YES,
        @"services.Siri": @YES, @"services.PhotoAnalysis": @NO};
    return d;
}
NSArray<NSString *> *RKeys(void) { return [defaults().allKeys sortedArrayUsingSelector:@selector(compare:)]; }

static NSDictionary *gTouch, *gPower, *gServices;
static NSString *gSSH;
// 每组看第一个任务：launchd 记的 enable/disable 优先，没有就看配置里的 Disabled
static NSDictionary *services(void) {
    NSMutableDictionary *s = [NSMutableDictionary new];
    NSString *db = @"/private/var/db/com.apple.xpc.launchd/";
    NSDictionary *system = [NSDictionary dictionaryWithContentsOfFile:[db stringByAppendingString:@"disabled.plist"]];
    NSDictionary *user = [NSDictionary dictionaryWithContentsOfFile:[db stringByAppendingFormat:@"disabled.%u.plist", getuid()]];
    [RServices() enumerateKeysAndObjectsUsingBlock:^(NSString *name, NSArray<NSString *> *jobs, BOOL *stop) {
        NSDictionary *job = [NSDictionary dictionaryWithContentsOfFile:RServicePlist(jobs[0])];
        id off = job[@"Label"] ? ([jobs[0] hasPrefix:@"LaunchDaemons/"] ? system : user)[job[@"Label"]] : nil;
        s[name] = @(![off ?: job[@"Disabled"] boolValue]);
    }];
    NSString *hosts = [NSString stringWithContentsOfFile:HOSTS_FILE usedEncoding:NULL error:NULL];
    s[@"NoUpdates"] = @([hosts containsString:HOSTS_BEGIN]);
    return s;
}
void RRefresh(void) {
    gServices = services();
    gTouch = [NSDictionary dictionaryWithContentsOfFile:TOUCH_PLIST] ?: @{};
    NSDictionary *pm = CFBridgingRelease(IOPMCopyPMPreferences()), *b = pm[@"Battery Power"], *a = pm[@"AC Power"];
    NSMutableDictionary *p = [NSMutableDictionary new];
    if (b[@"Display Sleep Timer"]) p[@"batt"] = b[@"Display Sleep Timer"];
    if (a[@"Display Sleep Timer"]) p[@"ac"] = a[@"Display Sleep Timer"];
    if (a[@"System Sleep Timer"]) p[@"awake"] = @([a[@"System Sleep Timer"] intValue] == 0);
    gPower = p;
    gSSH = [[NSString stringWithContentsOfFile:SSH_MODE_FILE encoding:NSUTF8StringEncoding error:NULL]
        stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
    for (NSString *d in @[@"osk", @"rotate", @"homebutton", @"powerbutton", @"winbuttons", @"quitlast"])
        CFPreferencesAppSynchronize((__bridge CFStringRef)[@"com.refract." stringByAppendingString:d]);
}

static void split(NSString *key, NSString **domain, NSString **name) {
    NSRange dot = [key rangeOfString:@"."];
    *domain = [key substringToIndex:dot.location];
    *name = [key substringFromIndex:dot.location + 1];
}

static id rawGet(NSString *key) {               // 没设过 = nil
    NSString *d, *n;
    split(key, &d, &n);
    if ([d isEqual:@"touch"]) return gTouch[n];
    if ([d isEqual:@"power"]) return gPower[n];
    if ([d isEqual:@"ssh"]) return gSSH.length ? gSSH : nil;
    if ([d isEqual:@"services"]) return gServices[n];
    return CFBridgingRelease(CFPreferencesCopyAppValue((__bridge CFStringRef)n,
                                                       (__bridge CFStringRef)[@"com.refract." stringByAppendingString:d]));
}
id RGet(NSString *key) {
    id v = rawGet(key), def = defaults()[key];
    if (!v) return def;
    if ([def isKindOfClass:NSString.class] != [v isKindOfClass:NSString.class]) return def;
    return v;
}

// ---- 助手 ----
static NSXPCConnection *gLink;
static dispatch_group_t gPending;
static void failed(NSString *why) {
    dispatch_async(dispatch_get_main_queue(), ^{
        RRefresh();
        [NSNotificationCenter.defaultCenter postNotificationName:RFailed object:L(why)];
        [NSNotificationCenter.defaultCenter postNotificationName:RChanged object:nil];
    });
}
static void helper(void (^ask)(id<RefractHelper> a, HelperReply reply)) {
    if (!gPending) gPending = dispatch_group_create();
    if (!gLink) {
        gLink = [[NSXPCConnection alloc] initWithMachServiceName:HELPER_SERVICE options:NSXPCConnectionPrivileged];
        gLink.remoteObjectInterface = [NSXPCInterface interfaceWithProtocol:@protocol(RefractHelper)];
        gLink.invalidationHandler = ^{ dispatch_async(dispatch_get_main_queue(), ^{ gLink = nil; }); };
        [gLink resume];
    }
    dispatch_group_enter(gPending);
    __block BOOL done = NO;                     // 出错回调和应答只会来一个，防万一
    void (^finish)(NSString *) = ^(NSString *error) {
        if (done) return;
        done = YES;
        if (error) failed(error);
        dispatch_group_leave(gPending);
    };
    id<RefractHelper> proxy = [gLink remoteObjectProxyWithErrorHandler:^(NSError *e) {
        finish(@"the Refract service did not answer");
    }];
    ask(proxy, finish);
}
void RPendingWait(void) {
    if (gPending) dispatch_group_wait(gPending, dispatch_time(DISPATCH_TIME_NOW, 20 * NSEC_PER_SEC));
}

static NSData *askAdmin(void) {
    static AuthorizationRef auth;               // 留着：助手验证时它必须还有效
    if (auth) AuthorizationFree(auth, kAuthorizationFlagDestroyRights);
    auth = NULL;
    if (AuthorizationCreate(NULL, NULL, 0, &auth)) return nil;
    AuthorizationItem item = {HELPER_RIGHT, 0, NULL, 0};
    AuthorizationRights rights = {1, &item};
    if (AuthorizationCopyRights(auth, &rights, NULL, kAuthorizationFlagInteractionAllowed | kAuthorizationFlagExtendRights |
                                kAuthorizationFlagPreAuthorize, NULL)) return nil;
    AuthorizationExternalForm form;
    return AuthorizationMakeExternalForm(auth, &form) ? nil : [NSData dataWithBytes:&form length:sizeof form];
}

// ---- 写 ----
static void kickAgent(NSString *label) {
    char target[96];
    snprintf(target, sizeof target, "gui/%u/%s", getuid(), label.UTF8String);
    char *args[] = {"/bin/launchctl", "kickstart", target, NULL}, *env[] = {NULL};
    pid_t pid;
    posix_spawn(&pid, args[0], NULL, NULL, args, env);
}

static void rawSet(NSString *key, id v) {       // v 为 nil：删掉，回到默认
    NSString *d, *n;
    split(key, &d, &n);
    if ([d isEqual:@"touch"]) {
        NSMutableDictionary *t = [gTouch mutableCopy] ?: [NSMutableDictionary new];
        t[n] = v;
        gTouch = t;                             // 界面先跟上，助手报错时 RRefresh 会改回来
        helper(^(id<RefractHelper> a, HelperReply r) { [a setTouch:n value:v reply:r]; });
        return;
    }
    if ([d isEqual:@"power"]) {
        NSMutableDictionary *p = [gPower mutableCopy] ?: [NSMutableDictionary new];
        p[n] = v;
        gPower = p;
        int minutes = [v ?: defaults()[key] intValue];
        helper(^(id<RefractHelper> a, HelperReply r) { [a setPower:n minutes:minutes reply:r]; });
        return;
    }
    if ([d isEqual:@"services"]) {
        NSMutableDictionary *s = [gServices mutableCopy];
        s[n] = v ?: defaults()[key];
        gServices = s;
        BOOL on = [s[n] boolValue];
        helper(^(id<RefractHelper> a, HelperReply r) { [a setService:n on:on reply:r]; });
        return;
    }
    if ([d isEqual:@"ssh"]) {
        NSData *form = askAdmin();
        if (!form) {
            failed(@"cancelled");
            return;
        }
        gSSH = v;
        helper(^(id<RefractHelper> a, HelperReply r) { [a setSSH:v authorization:form reply:r]; });
        return;
    }
    CFStringRef domain = (__bridge CFStringRef)[@"com.refract." stringByAppendingString:d];
    CFPreferencesSetAppValue((__bridge CFStringRef)n, (__bridge CFPropertyListRef)v, domain);
    CFPreferencesAppSynchronize(domain);
    if ([d isEqual:@"osk"]) {
        notify_post("com.refract.osk.config");
        if ([n isEqual:@"PasswordKeyboard"]) {  // 登录窗口的键盘以 root 运行，读全局的那份
            NSString *kind = v ?: @"full";
            helper(^(id<RefractHelper> a, HelperReply r) { [a setPasswordKeyboard:kind reply:r]; });
        }
    } else if ([d isEqual:@"rotate"]) {
        notify_post("com.refract.rotate.config");
    } else if ([d isEqual:@"quitlast"]) {
        notify_post("com.refract.quitlast.config");
    } else if ([d isEqual:@"winbuttons"]) {     // 关掉时代理自己退出；打开时要重新拉起
        notify_post("com.refract.winbuttons.config");
        if (!v || [v boolValue]) kickAgent(@"com.refract.winbuttons");
    }
}
void RSet(NSString *key, id value) {
    if ([RGet(key) isEqual:value]) return;
    rawSet(key, value);
    [NSNotificationCenter.defaultCenter postNotificationName:RChanged object:nil];
}

// ---- 情景 ----  不含熄屏时间：那是用户自己定的，点一下卡片就改掉会让人以为设置没存住
NSDictionary *RProfile(NSString *name) {
    if ([name isEqual:@"tablet"])
        return @{@"osk.LauncherMode": @"both", @"osk.ButtonDrag": @"scroll", @"touch.OneFingerScroll": @YES,
                 @"rotate.AllowPortrait": @YES, @"winbuttons.Enabled": @YES};
    if ([name isEqual:@"computer"])
        return @{@"osk.LauncherMode": @"menubar", @"osk.ButtonDrag": @"move", @"touch.OneFingerScroll": @NO,
                 @"rotate.AllowPortrait": @NO, @"winbuttons.Enabled": @NO};
    return nil;
}
void RApply(NSDictionary *values) {
    for (NSString *k in [values.allKeys sortedArrayUsingSelector:@selector(compare:)])
        if (![RGet(k) isEqual:values[k]]) rawSet(k, values[k]);
    [NSNotificationCenter.defaultCenter postNotificationName:RChanged object:nil];
}
NSString *RActiveProfile(void) {
    for (NSString *p in @[@"tablet", @"computer"]) {
        BOOL same = YES;
        NSDictionary *v = RProfile(p);
        for (NSString *k in v) same = same && [RGet(k) isEqual:v[k]];
        if (same) return p;
    }
    return nil;
}

// ---- 原样 ----
#define ORIGINAL @"Original"
void RRememberOriginal(void) {
    NSUserDefaults *u = NSUserDefaults.standardUserDefaults;
    if ([u dictionaryForKey:ORIGINAL]) return;
    NSMutableDictionary *o = [NSMutableDictionary new];
    for (NSString *k in RKeys()) o[k] = rawGet(k);      // 没设过的不记：恢复时删掉
    [u setObject:o forKey:ORIGINAL];
}
void RRestoreOriginal(void) {
    NSDictionary *o = [NSUserDefaults.standardUserDefaults dictionaryForKey:ORIGINAL];
    if (!o) return;
    for (NSString *k in RKeys()) {
        if ([k hasPrefix:@"ssh."]) continue;            // 要管理员密码，不夹在一键恢复里
        id now = rawGet(k), was = o[k] ?: defaults()[k];
        if (now && ![now isEqual:was]) rawSet(k, o[k]);
    }
    [NSNotificationCenter.defaultCenter postNotificationName:RChanged object:nil];
}
