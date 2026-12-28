// retryfix.dylib：注入 LocalAuthentication 的 MechTouchId.bundle（coreauthd 里），指纹认出但没拿到授权时提示重试。
//
// 授权对话框（系统偏好设置的锁等）让 SEP 在指纹匹配时把授权写进 ACM 上下文，结果带着 credentialAdded。A8X 的 iOS sepOS
// 在手指已经离开传感器时照样报匹配，但不给授权（credentialAdded = NO）。MechTouchId 只看有没有匹配到指纹，按成功结束：
// 对话框关掉，随后核对授权失败（-1004），什么也没解开，也没有提示。
//
// 这里把"认出了但没有授权"当成没认出来：对话框照 macOS 的样子晃一下、继续等手指。没有放宽任何判断。
// 匹配操作设了 stopOnSuccess，报过匹配就自己结束，所以结束之后要重新开始匹配。
// 结束时先来状态 4（已结束），再来 finishedWithReason:。MechTouchId 收到状态 4 时如果还没认出来，就按"传感器没了"
// （Biometry lost）判失败，锁屏只剩输密码；所以等着重试的那次操作，状态 4 不交给它。
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <os/log.h>

// BiometricKit 和 LocalAuthentication 的私有接口，只列用到的
@protocol MechanismTouchId
- (BOOL)isRunning;
- (void)_startMatching;
@end
@protocol BKMatchOperation <NSObject>
- (id)credentialSet;
@end
@protocol BKMatchResultInfo <NSObject>
- (id)identity;
- (void)setIdentity:(id)identity;
- (BOOL)credentialAdded;
- (BOOL)resultIgnored;
@end

static const char kRetry;
static Ivar sOperation;                 // 正在进行的匹配操作；结束后为 nil
static void (*sMatched)(id, SEL, id, id);
static void (*sFinished)(id, SEL, id, NSInteger);
static void (*sState)(id, SEL, id, NSInteger);

static void restart(id<MechanismTouchId> self) {
    if (!objc_getAssociatedObject(self, &kRetry) || object_getIvar(self, sOperation)) return;
    objc_setAssociatedObject(self, &kRetry, nil, OBJC_ASSOCIATION_RETAIN);
    if ([self isRunning]) [self _startMatching];         // 次数用完或被取消时已经不在运行
}

// BiometricKit 是用到时才加载的，装钩子时还查不到它的类，所以在这里查
static BOOL refused(id<BKMatchOperation> operation, id<BKMatchResultInfo> result) {
    return [operation respondsToSelector:@selector(credentialSet)] && [result respondsToSelector:@selector(identity)] &&
           [result respondsToSelector:@selector(setIdentity:)] && [result respondsToSelector:@selector(credentialAdded)] &&
           [result respondsToSelector:@selector(resultIgnored)] &&
           [operation credentialSet] && [result identity] && ![result credentialAdded] && ![result resultIgnored];
}

static void matched(id<MechanismTouchId> self, SEL cmd, id<BKMatchOperation> operation, id<BKMatchResultInfo> result) {
    if (refused(operation, result)) {
        os_log(OS_LOG_DEFAULT, "refract retryfix: matched without credential, asking again");
        [result setIdentity:nil];
        objc_setAssociatedObject(self, &kRetry, @YES, OBJC_ASSOCIATION_RETAIN);
    }
    sMatched(self, cmd, operation, result);
    restart(self);
}

static void stateChanged(id<MechanismTouchId> self, SEL cmd, id operation, NSInteger state) {
    if (state == 4 && operation && operation == object_getIvar(self, sOperation) &&
        objc_getAssociatedObject(self, &kRetry) && [self isRunning])
        return;                                          // 紧接着的 finishedWithReason: 里重新开始
    sState(self, cmd, operation, state);
}

static void finished(id<MechanismTouchId> self, SEL cmd, id operation, NSInteger reason) {
    sFinished(self, cmd, operation, reason);
    restart(self);
}

__attribute__((constructor)) static void install(void) {
    Class mechanism = objc_getClass("MechanismTouchId");
    Method onMatched = class_getInstanceMethod(mechanism, NSSelectorFromString(@"_matchOperation:matchedWithResult:"));
    Method onFinished = class_getInstanceMethod(mechanism, NSSelectorFromString(@"_operation:finishedWithReason:"));
    Method onState = class_getInstanceMethod(mechanism, NSSelectorFromString(@"_operation:stateChanged:"));
    sOperation = class_getInstanceVariable(mechanism, "_matchOperation");
    if (!onMatched || !onFinished || !onState || !sOperation || ![mechanism instancesRespondToSelector:@selector(_startMatching)] ||
        ![mechanism instancesRespondToSelector:@selector(isRunning)])
        return;
    sMatched = (void *)method_getImplementation(onMatched);
    sFinished = (void *)method_getImplementation(onFinished);
    sState = (void *)method_getImplementation(onState);
    method_setImplementation(onMatched, (IMP)matched);
    method_setImplementation(onState, (IMP)stateChanged);
    method_setImplementation(onFinished, (IMP)finished);
}
