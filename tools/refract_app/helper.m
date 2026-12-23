// refract-settingsd：LaunchDaemon（root），按需由 launchd 拉起，空闲 20 秒后退出。替 Refract.app 改要 root 的几项：
// 触摸插件的偏好、pmset 的几个时长、登录窗口的键盘样子、SSH 的开放范围。
// 谁能用：占着控制台的管理员用户。SSH 另外要当场输管理员密码（HELPER_RIGHT）。
#import "helper.h"
#import <Security/Security.h>
#import <SystemConfiguration/SystemConfiguration.h>
#include <membership.h>
#include <notify.h>
#include <spawn.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <pwd.h>
#include <unistd.h>

static int run(const char *const *args) {
    pid_t pid;
    int st;
    char *env[] = {"PATH=/usr/bin:/bin:/usr/sbin:/sbin", NULL};
    if (posix_spawn(&pid, args[0], NULL, NULL, (char *const *)args, env) || waitpid(pid, &st, 0) < 0) return -1;
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}
#define RUN(...) run((const char *const[]){__VA_ARGS__, NULL})

static BOOL allowedUser(uid_t uid) {
    uid_t console = 0;
    NSString *name = CFBridgingRelease(SCDynamicStoreCopyConsoleUser(NULL, &console, NULL));
    if (!name || uid != console || uid < 500) return NO;
    uuid_t user, group;
    int member = 0;
    return !mbr_uid_to_uuid(uid, user) && !mbr_gid_to_uuid(80, group) && !mbr_check_membership(user, group, &member) && member;
}

static dispatch_source_t gIdle;
static void touchIdle(void) {
    if (!gIdle) {
        gIdle = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(gIdle, ^{ exit(0); });
        dispatch_activate(gIdle);
    }
    dispatch_source_set_timer(gIdle, dispatch_time(DISPATCH_TIME_NOW, 20 * NSEC_PER_SEC), DISPATCH_TIME_FOREVER, NSEC_PER_SEC);
}

@interface Helper : NSObject <RefractHelper, NSXPCListenerDelegate>
@end
@implementation Helper
- (BOOL)listener:(NSXPCListener *)l shouldAcceptNewConnection:(NSXPCConnection *)c {
    if (!allowedUser(c.effectiveUserIdentifier)) return NO;
    c.exportedInterface = [NSXPCInterface interfaceWithProtocol:@protocol(RefractHelper)];
    c.exportedObject = self;
    [c resume];
    return YES;
}
// 所有改动都排到主队列上，一次一件
#define SERIAL(...) dispatch_async(dispatch_get_main_queue(), ^{ touchIdle(); reply(^NSString *{ __VA_ARGS__ }()); })

- (void)setTouch:(NSString *)key value:(NSNumber *)value reply:(HelperReply)reply {
    SERIAL({
        NSDictionary *numbers = @{@"ScrollSpeed": @[@0.01, @2], @"LongPress": @[@0.3, @3], @"HoldToDragDelay": @[@0.15, @2]};
        NSSet *bools = [NSSet setWithObjects:@"OneFingerScroll", @"Momentum", @"PinchEnabled", @"LongPressRightClick", nil];
        id v = nil;
        if ([bools containsObject:key]) v = value ? @(value.boolValue) : nil;
        else if (numbers[key]) {
            double d = value.doubleValue;
            if (value && !(d >= [numbers[key][0] doubleValue] && d <= [numbers[key][1] doubleValue])) return @"value refused";
            v = value ? @(d) : nil;
        } else return @"unknown setting";
        // 插件自己读这个文件（不经 cfprefsd），要求 root 所有、别人不可写：整份原子重写
        NSMutableDictionary *d = [NSMutableDictionary dictionaryWithContentsOfFile:TOUCH_PLIST] ?: [NSMutableDictionary new];
        d[key] = v;
        NSData *data = [NSPropertyListSerialization dataWithPropertyList:d format:NSPropertyListXMLFormat_v1_0 options:0 error:NULL];
        if (![data writeToFile:TOUCH_PLIST options:NSDataWritingAtomic error:NULL]) return @"could not write the file";
        chown(TOUCH_PLIST.fileSystemRepresentation, 0, 0);
        chmod(TOUCH_PLIST.fileSystemRepresentation, 0644);
        notify_post("com.refract.touch.config");
        return nil;
    });
}

- (void)setPower:(NSString *)key minutes:(int)minutes reply:(HelperReply)reply {
    SERIAL({
        if (minutes < 0 || minutes > 180) return @"value refused";
        const char *n = [NSString stringWithFormat:@"%d", minutes].UTF8String;
        int rc = [key isEqual:@"batt"] ? RUN("/usr/bin/pmset", "-b", "displaysleep", n)
               : [key isEqual:@"ac"] ? RUN("/usr/bin/pmset", "-c", "displaysleep", n)
               : [key isEqual:@"awake"] ? RUN("/usr/bin/pmset", "-c", "sleep", minutes ? "0" : "1") : -2;
        return rc == 0 ? nil : rc == -2 ? @"unknown setting" : @"the system refused";
    });
}

- (void)setPasswordKeyboard:(NSString *)kind reply:(HelperReply)reply {
    SERIAL({
        if (![@[@"full", @"pad"] containsObject:kind]) return @"value refused";
        CFStringRef app = CFSTR("com.refract.osk");
        CFPreferencesSetValue(CFSTR("PasswordKeyboard"), (__bridge CFStringRef)kind, app, kCFPreferencesAnyUser, kCFPreferencesAnyHost);
        return CFPreferencesSynchronize(app, kCFPreferencesAnyUser, kCFPreferencesAnyHost) ? nil : @"could not write the file";
    });
}

- (void)setSSH:(NSString *)mode authorization:(NSData *)authorization reply:(HelperReply)reply {
    SERIAL({
        if (![@[@"all", @"usb", @"off"] containsObject:mode]) return @"value refused";
        AuthorizationExternalForm form;
        AuthorizationRef auth = NULL;
        if (authorization.length != sizeof form) return @"an administrator password is needed";
        memcpy(&form, authorization.bytes, sizeof form);
        if (AuthorizationCreateFromExternalForm(&form, &auth)) return @"an administrator password is needed";
        AuthorizationItem item = {HELPER_RIGHT, 0, NULL, 0};
        AuthorizationRights rights = {1, &item};
        OSStatus ok = AuthorizationCopyRights(auth, &rights, NULL, kAuthorizationFlagExtendRights, NULL);
        AuthorizationFree(auth, kAuthorizationFlagDefaults);
        if (ok) return @"an administrator password is needed";
        NSString *script = [NSString stringWithContentsOfFile:@"/usr/local/etc/refract/sshd.sh" encoding:NSUTF8StringEncoding error:NULL];
        if (![script containsString:@"ssh-mode"]) return @"this version of Refract cannot do it yet";
        if (![[mode stringByAppendingString:@"\n"] writeToFile:SSH_MODE_FILE atomically:YES encoding:NSUTF8StringEncoding error:NULL])
            return @"could not write the file";
        chmod(SSH_MODE_FILE.fileSystemRepresentation, 0644);
        if ([mode isEqual:@"off"]) {
            RUN("/bin/launchctl", "disable", "system/com.refract.sshd");
            RUN("/bin/launchctl", "bootout", "system/com.refract.sshd");
            return nil;
        }
        RUN("/bin/launchctl", "enable", "system/com.refract.sshd");
        RUN("/bin/launchctl", "bootstrap", "system", "/Library/LaunchDaemons/com.refract.sshd.plist");   // 已经在跑时报错，不管
        return RUN("/bin/launchctl", "kickstart", "-k", "system/com.refract.sshd") ? @"the SSH service did not restart" : nil;
    });
}
@end

int main(void) {
    @autoreleasepool {
        // 权利定义：每次都要管理员当场验证，root 也不例外（默认的 system.privilege.admin 对 root 直接放行，验不出是谁）
        AuthorizationRef auth = NULL;
        if (!AuthorizationCreate(NULL, NULL, 0, &auth)) {
            NSDictionary *rule = @{@"class": @"user", @"group": @"admin", @"allow-root": @NO, @"shared": @NO, @"timeout": @30,
                                   @"version": @1};
            CFDictionaryRef old = NULL;
            if (AuthorizationRightGet(HELPER_RIGHT, &old))
                AuthorizationRightSet(auth, HELPER_RIGHT, (__bridge CFDictionaryRef)rule, NULL, NULL, NULL);
            if (old) CFRelease(old);
            AuthorizationFree(auth, kAuthorizationFlagDefaults);
        }
        static Helper *helper;
        helper = [Helper new];
        NSXPCListener *l = [[NSXPCListener alloc] initWithMachServiceName:HELPER_SERVICE];
        l.delegate = helper;
        [l resume];
        touchIdle();
        dispatch_main();
    }
}
