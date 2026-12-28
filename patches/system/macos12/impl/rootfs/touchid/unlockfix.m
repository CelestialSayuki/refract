// unlockfix.dylib：注入 loginwindow，手指抬得快时 Touch ID 解锁不再失败。
//
// 指纹匹配成功后，coreauthd 给 loginwindow 发 APEventTouchIDMatch（带 ACM 上下文），loginwindow 走到 PAM 才让
// coreauthd 核对这个上下文（pam_localauthentication → -[LAContext evaluatePolicy:1]）。实测隔 45–80 毫秒，机器忙时
// 1 秒。A8X 的 iOS sepOS 在手指离开传感器后就不再认这个授权（按现象推断），核对回 -1004，指纹对了也解不开。
//
// 这里收到事件就用同一个上下文做同样的核对，把结果留给随后的 PAM 核对。判断仍由 coreauthd 和 SEP 做：
// 核对没通过就什么也不留，PAM 照原路再问一次。留下的结果只认同一个上下文，只用一次，5 秒过期。
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <objc/runtime.h>
#include <os/lock.h>
#include <os/log.h>
#include <time.h>

@interface LAContext (RefractSPI)
- (instancetype)initWithExternalizedContext:(NSData *)data;
- (NSData *)externalizedContext;
- (NSDictionary *)evaluatePolicy:(NSInteger)policy options:(NSDictionary *)options error:(NSError **)error;
@end

enum { kEventTouchIDMatch = 4, kPolicyBiometrics = 1 };
static const uint64_t kLifetime = 5 * NSEC_PER_SEC;

static os_unfair_lock sLock = OS_UNFAIR_LOCK_INIT;
static NSData *sToken;                  // 已核对通过的上下文
static NSDictionary *sResult;           // coreauthd 对它的答复
static uint64_t sTime;

static void (*sEvent)(id, SEL, NSInteger, NSDictionary *, id);
static NSDictionary *(*sEvaluate)(id, SEL, NSInteger, NSDictionary *, NSError **);

static void store(NSData *token, NSDictionary *result) {
    os_unfair_lock_lock(&sLock);
    sToken = [token copy];
    sResult = result;
    sTime = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    os_unfair_lock_unlock(&sLock);
}

static NSDictionary *take(NSData *token) {
    NSDictionary *result = nil;
    os_unfair_lock_lock(&sLock);
    if (sToken && [sToken isEqualToData:token]) {
        if (clock_gettime_nsec_np(CLOCK_MONOTONIC) - sTime < kLifetime) result = sResult;
        sToken = nil;
        sResult = nil;
    }
    os_unfair_lock_unlock(&sLock);
    return result;
}

static void event(id self, SEL cmd, NSInteger event, NSDictionary *hints, id reply) {
    if (event == kEventTouchIDMatch) {
        store(nil, nil);
        NSData *token = [hints isKindOfClass:NSDictionary.class] ? hints[@2] : nil;
        if ([token isKindOfClass:NSData.class] && token.length) {
            LAContext *context = [[LAContext alloc] initWithExternalizedContext:token];
            NSError *error = nil;
            // 选项和 pam_localauthentication 一样：1000（kLAOptionNotInteractive）= 1，不弹界面
            NSDictionary *result = context ? sEvaluate(context, @selector(evaluatePolicy:options:error:),
                                                       kPolicyBiometrics, @{@1000: @1}, &error) : nil;
            if (result) store(token, result);
            os_log(OS_LOG_DEFAULT, "refract unlockfix: early check %{public}s (%ld)",
                   result ? "passed" : "refused", (long)error.code);
        }
    }
    sEvent(self, cmd, event, hints, reply);
}

static NSDictionary *evaluate(id self, SEL cmd, NSInteger policy, NSDictionary *options, NSError **error) {
    if (policy == kPolicyBiometrics) {
        NSDictionary *result = take([self externalizedContext]);
        if (result) {
            os_log(OS_LOG_DEFAULT, "refract unlockfix: using early check");
            return result;
        }
    }
    return sEvaluate(self, cmd, policy, options, error);
}

__attribute__((constructor)) static void install(void) {
    Method onEvent = class_getInstanceMethod(objc_getClass("LWAuthServiceManager"), @selector(event:eventHints:reply:));
    Method onEvaluate = class_getInstanceMethod(LAContext.class, @selector(evaluatePolicy:options:error:));
    if (!onEvent || !onEvaluate || ![LAContext instancesRespondToSelector:@selector(initWithExternalizedContext:)] ||
        ![LAContext instancesRespondToSelector:@selector(externalizedContext)])
        return;
    sEvaluate = (void *)method_getImplementation(onEvaluate);
    sEvent = (void *)method_getImplementation(onEvent);
    method_setImplementation(onEvaluate, (IMP)evaluate);
    method_setImplementation(onEvent, (IMP)event);
}
