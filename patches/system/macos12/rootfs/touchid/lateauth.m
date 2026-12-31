// 编进 retryfix.dylib（coreauthd 里）：登录窗口和授权对话框用指纹通过后，隔一会儿再核对也算数。
//
// 指纹匹配成功时 coreauthd 当场向 SEP 核对过授权。随后 authorizationhost 起 PAM，用同一个上下文再核对一次，
// 实测隔 0.4–1.3 秒。A8X 的 iOS sepOS 在手指离开传感器后不再认这个授权，回 -7 或 -1004，指纹对了也登不进去。
// （锁屏是同一个问题，由 unlockfix 在 loginwindow 里处理：它问的是另一个 coreauthd。）
//
// 这里记下当场核对的结果，同一个上下文随后的后台核对失败时交出来：只认这个上下文，只用一次，5 秒过期。
// 其他错误（没有权限等）原样返回。
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <os/log.h>
#include <time.h>

enum { kPolicyBiometrics = 1, kNotEnrolled = -7, kNotInteractive = -1004 };
static const uint64_t kLifetime = 5 * NSEC_PER_SEC;
static const char kPassed;

typedef void (^Reply)(NSDictionary *, NSError *);
static void (*sEvaluate)(id, SEL, NSInteger, NSDictionary *, id, id, id, Reply);

static void evaluate(id self, SEL cmd, NSInteger policy, NSDictionary *options, id ui, id originator, id request, Reply reply) {
    if (policy != kPolicyBiometrics || !reply) {
        sEvaluate(self, cmd, policy, options, ui, originator, request, reply);
        return;
    }
    BOOL background = !ui && [options[@1000] boolValue];                    // 1000：kLAOptionNotInteractive
    sEvaluate(self, cmd, policy, options, ui, originator, request, ^(NSDictionary *result, NSError *error) {
        uint64_t now = clock_gettime_nsec_np(CLOCK_MONOTONIC);
        if (ui && result) {
            objc_setAssociatedObject(self, &kPassed, @[result, @(now)], OBJC_ASSOCIATION_RETAIN);
        } else if (background) {
            NSArray *passed = objc_getAssociatedObject(self, &kPassed);
            objc_setAssociatedObject(self, &kPassed, nil, OBJC_ASSOCIATION_RETAIN);
            if (!result && passed && now - [passed[1] unsignedLongLongValue] < kLifetime &&
                (error.code == kNotEnrolled || error.code == kNotInteractive)) {
                os_log(OS_LOG_DEFAULT, "refract lateauth: using the check made at match time (%ld)", (long)error.code);
                result = passed[0];
                error = nil;
            }
        }
        reply(result, error);
    });
}

__attribute__((constructor)) static void install(void) {
    Method m = class_getInstanceMethod(objc_getClass("Context"),
                                       NSSelectorFromString(@"evaluatePolicy:options:uiDelegate:originator:request:reply:"));
    if (m) sEvaluate = (void *)method_setImplementation(m, (IMP)evaluate);
}
