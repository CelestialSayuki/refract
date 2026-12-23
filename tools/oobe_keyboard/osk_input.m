// 🌐 键：切到输入法菜单里的下一个输入源；正在组字的，已输入的文本原样留在输入框里。接口见 osk.h。
//
// 做法与系统输入法菜单相同：请"有键盘焦点的 App"自己切，给它的 TSM 消息端口（com.apple.tsm.portname，每个进程一个）发
// 7 号消息。它收到后（HIToolbox 的 _TSMMessagePortCallBack → __TSMSetInputSourceSelected）先让旧输入法 commitComposition
// （没在组字就什么也不做），再停用旧的、启用新的，并通知菜单栏。所以这里不用判断是否在组字，更不发回车：猜错时
// 回车会换行，在聊天软件里会把消息发出去。
//
// 为什么不用另外两条路（21G115 的 HIToolbox 反汇编）：
//   快捷键 ⌃⌥空格（符号快捷键 61）：keyDown 只打开切换框、选中下一个，要等"修饰键变化"事件说 ⌃⌥ 松开了才真正切过去。
//     只发带 ⌃⌥ 标志的空格，切换就悬在那个 App 里：当时没反应，以后别的修饰键事件到了才生效，看上去就是自己又跳了
//   后台直接 TISSelectInputSource：先把全系统的"当前输入源"改掉，再给焦点 App 发同一个 7 号消息。App 若已经收到变更通知，
//     会认为新旧输入源相同，跳过停用、启用这一步：菜单栏图标变了，打字还是旧输入法，组字也没提交；它按文稿记的
//     输入源也还是旧的，下次激活时又选回去。只在找不到对方端口时才用它兜底
// 切换之后不再核对、不"纠正"：读数对不上时补选一次，会撤销用户这段时间里自己做的切换。
//
// 约束：切换期间键盘可以照常发按键，它们排在对方的事件队列里；对方主线程很忙时，紧跟着 🌐 的字母
// 有可能先于切换被处理。空闲时没有定时器，也不监听任何东西。
#import "osk.h"
#include <dlfcn.h>
#import <Carbon/Carbon.h>

#define KEY_SETTLE 0.12         // 刚发出的按键给对方留的处理时间：消息和按键走不同的队列，抢先了会丢下最后一个字母
#define TAP_BOUNCE 0.05         // 间隔比这还短的两次是同一次触摸（左右键各报一次），人连点两次至少隔 80 毫秒左右
#define SEND_TIMEOUT 0.5        // 对方端口的队列满了（卡死）才会等
#define REPLY_TIMEOUT 2.0       // 对方要等旧输入法提交、新输入法打开，A8X 上第一次打开输入法较慢

enum { TSM_SELECT_INPUT_SOURCE = 7 };       // 输入法菜单发给 App 的"选中这个输入源"

// 私有函数，21G115 上都有导出；运行时取，缺了就退回公开接口
static CFMessagePortRef (*createRemotePort)(CFAllocatorRef, CFStringRef, pid_t);
static Boolean (*flattenSource)(TISInputSourceRef, CFTypeRef *);    // 输入源 → 可以装进属性列表的描述，+1
static CFArrayRef (*copySourcesInMenuOrder)(void);
static CFArrayRef (*createSecureSources)(void);
static void (*invalidateSelectedState)(void);
static CGError (*keyFocusProcess)(ProcessSerialNumber *, Boolean *);
static OSStatus (*processPID)(const ProcessSerialNumber *, pid_t *);

static dispatch_queue_t queue;              // 发消息用：等回复最长 REPLY_TIMEOUT，不能占主线程
static NSMutableArray *waiting;             // 还没回报结果的 done
static NSUInteger pendingSteps;             // 还没处理的点按次数
static BOOL switching;
static NSTimeInterval lastKey, lastTap;

// ---- 纯逻辑 ----

// 从 current 往后走 steps 格，只停在 allowed 的上面，走到头回到开头。current 可以是 -1（当前输入源不在列表里）或本身
// 不允许（密码框里读到的还是拼音）：第一格都落在它后面第一个允许的上面。一个允许的都没有时返回 -1
static NSInteger nextIndex(NSInteger count, NSInteger current, NSUInteger steps, const BOOL *allowed) {
    NSInteger usable = 0, at = current;
    for (NSInteger i = 0; i < count; i++) usable += allowed[i] ? 1 : 0;
    if (!usable) return -1;
    while (steps--) {
        do at = (at + 1) % count; while (!allowed[at]);
    }
    return at;
}

// 同一次触摸报了两次：时间取自事件本身，主线程卡住后两次真正的连点一起到也不会误判
static BOOL isBounce(NSTimeInterval now, NSTimeInterval last) { return now - last >= 0 && now - last < TAP_BOUNCE; }

static NSTimeInterval settleDelay(NSTimeInterval now, NSTimeInterval key) {
    NSTimeInterval left = KEY_SETTLE - (now - key);
    return left <= 0 ? 0 : MIN(left, KEY_SETTLE);
}

// ---- 输入源 ----

static id property(id source, CFStringRef key) {
    return (__bridge id)TISGetInputSourceProperty((__bridge TISInputSourceRef)source, key);
}
static NSString *sourceID(id source) { return property(source, kTISPropertyInputSourceID); }

// 与输入法菜单相同的顺序（系统的快捷键也用它；TISCreateInputSourceList 不保证是这个顺序）。去掉带输入模式的输入法本身（如"拼音"这个
// 容器，选它等于没切）
static NSArray *menuSources(void) {
    NSArray *listed = copySourcesInMenuOrder ? CFBridgingRelease(copySourcesInMenuOrder()) : nil;
    if (!listed.count) listed = CFBridgingRelease(TISCreateInputSourceList(NULL, false));
    NSMutableArray *all = [NSMutableArray array];
    for (id s in listed) {
        if (sourceID(s) && [property(s, kTISPropertyInputSourceCategory) isEqual:(__bridge id)kTISCategoryKeyboardInputSource] &&
            [property(s, kTISPropertyInputSourceIsSelectCapable) boolValue] &&
            [property(s, kTISPropertyInputSourceIsEnabled) boolValue] &&
            ![property(s, kTISPropertyInputSourceType) isEqual:(__bridge id)kTISTypeKeyboardInputMethodModeEnabled])
            [all addObject:s];
    }
    return all;
}

// HIToolbox 在本进程里缓存"当前输入源"，靠通知作废；通知要等主线程回到 runloop 才处理，读之前先自己作废
static NSString *currentSourceID(void) {
    if (invalidateSelectedState) invalidateSelectedState();
    id now = CFBridgingRelease(TISCopyCurrentKeyboardInputSource());
    return now ? sourceID(now) : nil;
}

// 键盘焦点所在的进程，不一定是最前面的 App（聚焦搜索这类面板不激活自己）
static pid_t focusedPID(void) {
    ProcessSerialNumber psn = {0, 0};
    Boolean stolen = false;
    pid_t pid = 0;
    if (keyFocusProcess && processPID && !keyFocusProcess(&psn, &stolen) && !processPID(&psn, &pid) && pid > 0 &&
        pid != getpid()) return pid;
    pid = NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;
    return pid == getpid() ? 0 : pid;
}

// 密码框里只能用一部分输入源，选别的会被对方悄悄换掉，点多少次都过不去，所以先跳过。安全输入是全局状态，有的 App
// 在后台忘了关：只认焦点进程自己开的，否则会一直切不到中文
static BOOL inSecureField(pid_t focused) {
    if (!IsSecureEventInputEnabled()) return NO;
    NSDictionary *session = CFBridgingRelease(CGSessionCopyCurrentDictionary());
    NSNumber *owner = session[@"kCGSSessionSecureInputPID"];
    return !owner || !focused || owner.intValue == focused;
}

static id targetSource(NSUInteger steps, pid_t focused) {
    NSArray *all = menuSources();
    NSString *current = currentSourceID();
    if (all.count < 2) return nil;
    NSArray *secure = nil;
    if (inSecureField(focused))
        secure = CFBridgingRelease(createSecureSources ? createSecureSources()
                                                       : TISCreateASCIICapableInputSourceList());
    NSMutableSet *secureIDs = [NSMutableSet set];
    for (id s in secure) if (sourceID(s)) [secureIDs addObject:sourceID(s)];
    BOOL allowed[all.count];
    memset(allowed, 0, sizeof allowed);
    NSInteger at = -1;
    for (NSUInteger i = 0; i < all.count; i++) {
        allowed[i] = !secure || [secureIDs containsObject:sourceID(all[i])];
        if ([sourceID(all[i]) isEqual:current]) at = (NSInteger)i;
    }
    NSInteger to = nextIndex((NSInteger)all.count, at, steps, allowed);
    return to < 0 || to == at ? nil : all[(NSUInteger)to];
}

// ---- 切换 ----

typedef NS_ENUM(int, SendResult) {
    SendDone,           // 对方回报切好了
    SendRefused,        // 消息没送出去（没有端口），或对方回报没切成：可以兜底
    SendUnknown,        // 对方卡住了、中途退出了：消息可能之后才被处理，不能再插手
};

// 在 queue 上跑：等回复时跑的是这个线程自己的 runloop
static SendResult askFocusedApp(pid_t pid, NSData *request) {
    CFMessagePortRef port = createRemotePort(NULL, CFSTR("com.apple.tsm.portname"), pid);
    if (!port) return SendRefused;
    CFDataRef data = NULL;
    SInt32 rc = CFMessagePortSendRequest(port, TSM_SELECT_INPUT_SOURCE, (__bridge CFDataRef)request, SEND_TIMEOUT,
                                         REPLY_TIMEOUT, kCFRunLoopDefaultMode, &data);
    CFMessagePortInvalidate(port);
    CFRelease(port);
    NSData *reply = CFBridgingRelease(data);
    if (rc != kCFMessagePortSuccess) return SendUnknown;
    NSDictionary *d = reply ? [NSPropertyListSerialization propertyListWithData:reply options:0 format:NULL error:NULL] : nil;
    if (![d isKindOfClass:NSDictionary.class]) return SendDone;
    NSNumber *error = d[@"tsmInputModeReplyToServerErrorKey"];
    return [error isKindOfClass:NSNumber.class] && error.intValue ? SendRefused : SendDone;
}

static NSData *selectRequest(id source) {
    CFTypeRef flat = NULL;
    if (!createRemotePort || !flattenSource || !flattenSource((__bridge TISInputSourceRef)source, &flat)) return nil;
    return [NSPropertyListSerialization dataWithPropertyList:@{@"tsmInputSourceSelectedInpSrcKey": CFBridgingRelease(flat)}
                                                      format:NSPropertyListXMLFormat_v1_0 options:0 error:NULL];
}

static void step(void);

static void finish(SendResult result, id target) {
    if (result == SendRefused) TISSelectInputSource((__bridge TISInputSourceRef)target);
    if (result == SendUnknown) pendingSteps = 0;        // 对方卡着：攒下的点按不再发，免得它醒来后连切好几次
    if (pendingSteps) {                                 // 等回复时又点了：接着走
        step();
        return;
    }
    switching = NO;
    NSArray *blocks = waiting;
    waiting = nil;
    if (invalidateSelectedState) invalidateSelectedState();     // done 里会读当前布局
    for (void (^done)(void) in blocks) done();
}

// 把攒下的点按一次走完（两个输入源时连点两次正好回到原处，不用切）
static void step(void) {
    NSUInteger steps = pendingSteps;
    pendingSteps = 0;
    pid_t pid = focusedPID();
    id target = targetSource(steps, pid);
    if (!target) {
        finish(SendDone, nil);
        return;
    }
    NSData *request = pid ? selectRequest(target) : nil;
    if (!request) {
        finish(SendRefused, target);
        return;
    }
    dispatch_async(queue, ^{
        SendResult result;
        @autoreleasepool { result = askFocusedApp(pid, request); }
        dispatch_async(dispatch_get_main_queue(), ^{ finish(result, target); });
    });
}

// ---- 接口 ----

// 只取函数地址：开机早期就会调，这时不碰 TIS 和 WindowServer
void OSKInputStart(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        queue = dispatch_queue_create("com.refract.osk.input", DISPATCH_QUEUE_SERIAL);
        createRemotePort = dlsym(RTLD_DEFAULT, "CFMessagePortCreatePerProcessRemote");
        flattenSource = dlsym(RTLD_DEFAULT, "_CreateFlattenedInputSource");
        copySourcesInMenuOrder = dlsym(RTLD_DEFAULT, "_TSMCopySelectableInputSourcesInUIOrder");
        createSecureSources = dlsym(RTLD_DEFAULT, "TISCreateSecureKeyboardInputSourceList");
        invalidateSelectedState = dlsym(RTLD_DEFAULT, "_InvalidateAllSelectedInputSourceState");
        keyFocusProcess = dlsym(RTLD_DEFAULT, "SLPSGetKeyFocusProcess");
        processPID = dlsym(RTLD_DEFAULT, "GetProcessPID");
    });
}

// 组字由对方的输入法自己提交，这里只需要知道最后一个键是什么时候发的
void OSKInputNoteKey(__unused CGKeyCode code, __unused CGEventFlags flags) {
    lastKey = NSProcessInfo.processInfo.systemUptime;
}

void OSKInputNext(void (^done)(void)) {
    OSKInputStart();
    NSTimeInterval now = NSProcessInfo.processInfo.systemUptime;
    NSEvent *e = NSApp.currentEvent;
    BOOL mouse = e && (NSEventMaskFromType(e.type) & (NSEventMaskLeftMouseDown | NSEventMaskLeftMouseUp |
                                                      NSEventMaskRightMouseDown | NSEventMaskRightMouseUp));
    NSTimeInterval tap = mouse ? e.timestamp : now;
    BOOL bounce = isBounce(tap, lastTap);
    lastTap = tap;
    if (bounce && !switching) {
        if (done) done();
        return;
    }
    if (done) {
        if (!waiting) waiting = [NSMutableArray array];
        [waiting addObject:[done copy]];
    }
    if (bounce) return;
    pendingSteps++;
    if (switching) return;
    switching = YES;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(settleDelay(now, lastKey) * NSEC_PER_SEC)),
                   dispatch_get_main_queue(), ^{ step(); });
}
