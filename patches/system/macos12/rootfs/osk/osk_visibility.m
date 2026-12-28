// 键盘和浮动按钮什么时候出现。前半是纯状态机（只有 C 结构和两个函数，不碰系统，测试直接调），后半是设置助理期间
// 盯输入焦点的 AX 观察者。系统通知怎么变成事件、计时器、窗口动画在 refract-osk.m 的 Controller 里。
//
// 21G115 上的依据（反汇编 loginwindow、PowerChime）：
//   充电提示：PowerChime.app 画（窗口层级 2005，放进自建的 1000 级空间，至少显示 2 秒再用 2 秒淡出）。只在熄屏、且
//     IOPM 的"用户在操作"（IOPMUserIsActive）为假时插电才出，用户一动马上收。它没有显示/收起的通知，所以用同一个信号
//     反着判断：屏幕亮了但用户没在操作 = 可能是充电提示（或别的自动亮屏），什么都不显示
//   锁屏：screenIsLocked 在盖黑色遮罩窗时就发（随后多半熄屏）；真正的锁屏界面要等用户在操作才建，窗口显示出来后发
//     分布式通知 com.apple.screenLockUIIsShown，收掉时发 …IsHidden。界面已经出来过、又熄屏再亮，不会重发
//   登录窗口：SecurityAgent 显示好界面后发分布式通知 com.apple.SecurityAgent.consoleLogin.UIShown，loginwindow 随后发
//     Darwin 通知 com.apple.system.loginwindow.loginUIUp
#import "osk.h"

// ---- 状态机 ----

OSKContext OSKVisContext(const OSKVis *s) {
    if (s->login) return s->setup && !s->uiShown ? OSKContextSetup : OSKContextSecure;  // 没设置完的登录会话 = Language Chooser
    return s->locked ? OSKContextSecure : s->setup ? OSKContextSetup : OSKContextDesktop;
}

static void newLock(OSKVis *s) {
    if (s->locked || s->login) return;              // 重复的通知，或"界面已显示"先到了：不动用户在锁屏上收起过的键盘
    s->locked = s->secureOpen = YES;
    s->uiShown = s->uiOverdue = NO;
}

void OSKVisStep(OSKVis *s, OSKVisEvent event, NSUInteger field) {
    switch (event) {
    case OSKDisplayAsleep:
        s->awake = s->present = s->uiOverdue = NO;
        break;
    case OSKDisplayAwake:
        s->awake = YES;
        break;
    case OSKUserActive:                             // 可能比亮屏通知先到：先记着，熄屏才清
        s->present = YES;
        break;
    case OSKUserInactive: {                         // 看着锁屏发呆也会变成不活跃：已经显示出来的不收
        BOOL keyboard;
        if (OSKVisDecide(s, &keyboard) != OSKPhaseShow) s->present = NO;
    }
        break;
    case OSKLocked:
        newLock(s);
        break;
    case OSKUIShown:                                // 系统只在用户操作后才显示它，所以也算用户在；锁屏通知丢了也由它补上
        newLock(s);
        s->uiShown = YES;
        if (s->awake) s->present = YES;             // 熄屏后才送到的不算：否则下次插电亮屏，充电提示上就会冒出键盘
        break;
    case OSKUIHidden:
        if (!s->login) s->uiShown = s->uiOverdue = NO;
        break;
    case OSKUIOverdue:
        s->uiOverdue = YES;
        break;
    case OSKUnlocked:
        s->locked = NO;
        s->present = YES;
        if (!s->login) s->uiShown = s->uiOverdue = NO;
        break;
    case OSKSetupEnded:
        s->setup = s->setupOpen = s->manual = NO;
        s->field = s->dismissed = 0;
        break;
    case OSKFocus:
        s->field = field;
        if (!field) {
            if (!s->manual) s->setupOpen = NO;      // 手动打开的不自动收
        } else if (!s->setupOpen && field != s->dismissed) {
            s->setupOpen = YES;
        }
        break;
    case OSKUserOpen:
    case OSKUserClose: {
        BOOL open = event == OSKUserOpen;
        s->awake = s->present = YES;                // 按得到按钮就是亮着、有人：别的信号都丢了也要能打开
        switch (OSKVisContext(s)) {
        case OSKContextDesktop: s->desktopOpen = open; break;
        case OSKContextSecure: s->secureOpen = open; break;
        case OSKContextSetup:
            s->setupOpen = s->manual = open;
            s->dismissed = open ? 0 : s->field;     // 在这个输入框上收起过：它再得到焦点也不弹
            break;
        }
        break;
    }
    }
}

OSKVisPhase OSKVisDecide(const OSKVis *s, BOOL *keyboard) {
    OSKContext c = OSKVisContext(s);
    *keyboard = c == OSKContextDesktop ? s->desktopOpen : c == OSKContextSecure ? s->secureOpen : s->setupOpen;
    if (!s->awake) return OSKPhaseAsleep;
    if (!s->present) return OSKPhaseWaitUser;
    if (c == OSKContextSecure && !s->uiShown && !s->uiOverdue) return OSKPhaseWaitUI;
    return OSKPhaseShow;
}

// ---- 输入焦点（设置助理期间）----
// AX 查询是同步 IPC，对方卡住时要等超时，所以都放在自己的串行队列上，主线程只收结果。只听通知，不轮询；
// 没授权（首次开机 --grant 可能还没写完 TCC）、应用刚起还没准备好时有上限地重试，都失败就当没有焦点：
// 键盘不自动弹，浮动按钮一直在
#define AX_TIMEOUT 0.25             // 秒：一次 AX 查询最多等多久
#define FOCUS_RETRIES 6             // 应用没准备好、主线程忙得答不上来：隔 0.5、1、2……16 秒再问，共约半分钟
#define TRUST_RETRIES 12            // 没授权：2、4、8……最长隔 60 秒，共约 8 分钟；换应用、授权变化的通知也会重查
#define FOCUS_LEAVE_DELAY 0.3       // 秒：换输入框时焦点会空一下，过了还是空才算离开
#define KNOWN_FIELDS 8              // 记住最近几个输入框，认得出"又回到同一个"

static dispatch_queue_t gQueue;     // 以下除特别注明的都只在这个队列上读写
static AXObserverRef gObserver;
static AXUIElementRef gApp;
static pid_t gPid, gReportedPid;    // gReportedPid：最近一次报的结果是哪个应用的
static BOOL gRunning, gTrustPending;
static NSTimeInterval gDue;         // 排着的下一次查询的时刻，0 = 没有
static NSUInteger gCheck;           // 排得更早的查询来了，原来那次作废
static int gFocusTries, gTrustTries;
static CFTypeRef gKnown[KNOWN_FIELDS];
static NSUInteger gKnownID[KNOWN_FIELDS], gNextID;
static void (^gChanged)(NSUInteger);        // 主线程
static NSUInteger gReport;                  // 主线程：又有新结果时作废还没到点的"离开"
static NSMutableArray *gTokens;             // 主线程

static void unwatch(void) {
    if (gObserver) {
        CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(gObserver), kCFRunLoopCommonModes);
        CFRelease(gObserver);
    }
    if (gApp) CFRelease(gApp);
    gObserver = NULL, gApp = NULL, gPid = 0;
}

static void check(void);
static void checkAfter(double seconds) {
    NSTimeInterval due = NSProcessInfo.processInfo.systemUptime + seconds;
    if (gDue && gDue <= due) return;        // 一串通知合成一次；但不能让新通知等着排在很后面的重试
    gDue = due;
    NSUInteger mine = ++gCheck;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(seconds * NSEC_PER_SEC)), gQueue, ^{
        if (mine != gCheck) return;
        gDue = 0;
        if (gRunning) check();
    });
}

static void focusNote(AXObserverRef o, AXUIElementRef e, CFStringRef note, void *context) {     // 主线程
    (void)o, (void)e, (void)note, (void)context;
    dispatch_async(gQueue, ^{ gFocusTries = 0; checkAfter(0.05); });
}

static BOOL watch(pid_t pid) {
    if (gObserver && gPid == pid) return YES;
    unwatch();
    if (AXObserverCreate(pid, focusNote, &gObserver) != kAXErrorSuccess) {
        gObserver = NULL;
        return NO;
    }
    gApp = AXUIElementCreateApplication(pid);
    gPid = pid;
    AXUIElementSetMessagingTimeout(gApp, AX_TIMEOUT);
    if (AXObserverAddNotification(gObserver, gApp, kAXFocusedUIElementChangedNotification, NULL) != kAXErrorSuccess) {
        unwatch();
        return NO;
    }
    AXObserverAddNotification(gObserver, gApp, kAXFocusedWindowChangedNotification, NULL);
    CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(gObserver), kCFRunLoopCommonModes);
    return YES;
}

// 能打字的框：单行、多行、可编辑的组合框（密码框的角色也是 AXTextField）。许可协议那种只读文本视图的值不可写，不算。
// 返回查询本身成没成：对方忙得没答上来不等于"不是输入框"，要重试
static AXError acceptsText(AXUIElementRef e, BOOL *accepts) {
    AXUIElementSetMessagingTimeout(e, AX_TIMEOUT);
    CFTypeRef role = NULL;
    *accepts = NO;
    AXError r = AXUIElementCopyAttributeValue(e, kAXRoleAttribute, &role);
    if (r != kAXErrorSuccess || !role) return r;
    BOOL field = CFEqual(role, kAXTextFieldRole), other = CFEqual(role, kAXTextAreaRole) || CFEqual(role, kAXComboBoxRole);
    CFRelease(role);
    if (!field && !other) return kAXErrorSuccess;
    Boolean settable = false;
    r = AXUIElementIsAttributeSettable(e, kAXValueAttribute, &settable);
    *accepts = r == kAXErrorSuccess ? settable : field;
    return field ? kAXErrorSuccess : r;
}

static NSUInteger fieldID(AXUIElementRef e) {
    for (int i = 0; i < KNOWN_FIELDS; i++)
        if (gKnown[i] && CFEqual(gKnown[i], e)) return gKnownID[i];
    NSUInteger slot = gNextID++ % KNOWN_FIELDS;
    if (gKnown[slot]) CFRelease(gKnown[slot]);
    gKnown[slot] = CFRetain(e);
    return gKnownID[slot] = gNextID;                // 从 1 起，0 留给"没有"
}

static void report(NSUInteger field) {
    dispatch_async(dispatch_get_main_queue(), ^{
        NSUInteger mine = ++gReport;
        if (field) {
            if (gChanged) gChanged(field);
            return;
        }
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(FOCUS_LEAVE_DELAY * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{ if (mine == gReport && gChanged) gChanged(0); });
    });
}

static void check(void) {
    if (!AXIsProcessTrusted()) {
        gReportedPid = 0;
        unwatch();
        report(0);
        if (gTrustPending || gTrustTries >= TRUST_RETRIES) return;
        double wait = MIN(60, 2 << MIN(gTrustTries++, 5));
        gTrustPending = YES;
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(wait * NSEC_PER_SEC)), gQueue, ^{
            gTrustPending = NO;
            if (gRunning) check();
        });
        return;
    }
    NSRunningApplication *front = NSWorkspace.sharedWorkspace.frontmostApplication;
    if (!front || front.processIdentifier == getpid()) {
        gReportedPid = 0;
        unwatch();
        report(0);
        return;
    }
    CFTypeRef e = NULL;
    BOOL watching = watch(front.processIdentifier);
    AXError r = watching ? AXUIElementCopyAttributeValue(gApp, kAXFocusedUIElementAttribute, &e) : kAXErrorCannotComplete;
    NSUInteger field = 0;
    BOOL accepts = NO;
    if (r == kAXErrorSuccess && e) r = acceptsText((AXUIElementRef)e, &accepts);
    if (accepts) field = fieldID((AXUIElementRef)e);
    if (e) CFRelease(e);
    // 还是同一个应用、只是没答上来：先不下结论，免得正用着的键盘收起又弹出；重试完了还不行才当没有焦点
    BOOL retry = (r == kAXErrorCannotComplete || r == kAXErrorInvalidUIElement) && gFocusTries < FOCUS_RETRIES;
    if (!retry || front.processIdentifier != gReportedPid) {
        gReportedPid = front.processIdentifier;
        report(field);
    }
    if (retry) checkAfter(0.5 * (1 << gFocusTries++));
}

static void recheck(void) {
    dispatch_async(gQueue, ^{ gFocusTries = 0; checkAfter(0.05); });
}

void OSKFocusStart(void (^changed)(NSUInteger field)) {
    if (gChanged) return;
    gChanged = [changed copy];
    if (!gQueue) gQueue = dispatch_queue_create("com.refract.osk.focus", DISPATCH_QUEUE_SERIAL);
    NSNotificationCenter *wc = NSWorkspace.sharedWorkspace.notificationCenter;
    gTokens = [NSMutableArray new];
    for (NSNotificationName name in @[NSWorkspaceDidActivateApplicationNotification,
                                      NSWorkspaceDidTerminateApplicationNotification])
        [gTokens addObject:[wc addObserverForName:name object:nil queue:nil
                                       usingBlock:^(NSNotification *n __unused) { recheck(); }]];
    static dispatch_once_t once;    // 辅助功能授权变了（--grant 写完 TCC、重启 tccd）；没在跑时 check 不会执行
    dispatch_once(&once, ^{
        [NSDistributedNotificationCenter.defaultCenter addObserverForName:@"com.apple.accessibility.api" object:nil queue:nil
                                                               usingBlock:^(NSNotification *n __unused) { recheck(); }];
    });
    dispatch_async(gQueue, ^{
        gRunning = YES;
        gFocusTries = gTrustTries = 0;
        checkAfter(0);
    });
}

void OSKFocusStop(void) {
    if (!gChanged) return;
    gChanged = nil;
    for (id token in gTokens) [NSWorkspace.sharedWorkspace.notificationCenter removeObserver:token];
    gTokens = nil;
    dispatch_async(gQueue, ^{
        gRunning = NO;
        gReportedPid = 0;
        unwatch();
        for (int i = 0; i < KNOWN_FIELDS; i++) {
            if (gKnown[i]) CFRelease(gKnown[i]);
            gKnown[i] = NULL;
        }
    });
}
