// 显示时机状态机（osk_visibility.m 前半）：按真实的通知顺序、乱序、丢通知各走一遍
#import "osk.h"

static int gBad, gTotal;
static OSKVis s;
static OSKVisPhase phase(void) { BOOL k; return OSKVisDecide(&s, &k); }
static BOOL keyboard(void) { BOOL k; return OSKVisDecide(&s, &k) == OSKPhaseShow && k; }
static BOOL onlyButton(void) { BOOL k; return OSKVisDecide(&s, &k) == OSKPhaseShow && !k; }
static void focus(NSUInteger field) { OSKVisStep(&s, OSKFocus, field); }
static void check(BOOL ok, const char *what) {
    gTotal++;
    if (ok) return;
    gBad++;
    printf("FAIL %s\n", what);
}
#define EV(...) do { \
    const OSKVisEvent events[] = {__VA_ARGS__}; \
    for (size_t i = 0; i < sizeof(events) / sizeof(*events); i++) OSKVisStep(&s, events[i], 0); } while (0)
static void start(BOOL login, BOOL setup) {
    s = (OSKVis){.login = login, .setup = setup, .awake = YES, .present = YES, .secureOpen = YES};
}

static void testDesktopAndLock(void) {
    start(NO, NO);
    check(onlyButton(), "桌面：只有按钮");
    EV(OSKUserInactive); check(phase() == OSKPhaseShow, "桌面发呆不收");
    EV(OSKUserOpen); check(keyboard(), "桌面手动开");
    focus(3), focus(0); check(keyboard(), "桌面不理焦点");
    EV(OSKLocked); check(phase() == OSKPhaseWaitUI, "锁屏黑遮罩时不显示");
    EV(OSKDisplayAsleep); check(phase() == OSKPhaseAsleep, "熄屏");
    EV(OSKDisplayAwake); check(phase() == OSKPhaseWaitUser, "充电提示亮屏：不显示");
    EV(OSKUserInactive, OSKDisplayAsleep); check(phase() == OSKPhaseAsleep, "提示结束又熄屏");
    EV(OSKUserActive); check(phase() == OSKPhaseAsleep, "用户活动先于亮屏通知");
    EV(OSKDisplayAwake); check(phase() == OSKPhaseWaitUI, "亮屏后等界面");
    EV(OSKUIShown); check(keyboard(), "界面出来才显示");
    EV(OSKUserInactive); check(keyboard(), "看着锁屏发呆不收");
    EV(OSKUserClose); check(onlyButton(), "锁屏上收起留按钮");
    EV(OSKLocked); check(onlyButton(), "重复锁屏通知不弹回");
    EV(OSKUserOpen, OSKDisplayAsleep, OSKDisplayAwake); check(phase() == OSKPhaseWaitUser, "界面出来过、再熄屏插电仍不显示");
    EV(OSKUserActive); check(keyboard(), "再亮屏不重发 UIShown 也能显示");
    EV(OSKUIHidden); check(phase() == OSKPhaseWaitUI, "界面收起先淡出");
    EV(OSKUnlocked); check(keyboard(), "解锁恢复桌面开着的键盘");
    EV(OSKLocked, OSKUserClose, OSKUnlocked); check(keyboard(), "锁屏上的收起不影响桌面");
    EV(OSKLocked, OSKUIShown); check(keyboard(), "下次锁屏仍自动显示");
}

static void testLostNotes(void) {
    start(NO, NO);
    EV(OSKUIShown); check(s.locked && keyboard(), "丢锁屏通知：UIShown 补上");
    EV(OSKLocked); check(keyboard(), "UIShown 先于锁屏通知");
    EV(OSKUnlocked); check(onlyButton() && !s.uiShown, "丢 UIHidden");
    EV(OSKLocked); check(phase() == OSKPhaseWaitUI, "再锁重新等");
    EV(OSKUIOverdue); check(keyboard(), "丢 UIShown：超时兜底");
    EV(OSKDisplayAsleep, OSKDisplayAwake, OSKUserActive); check(phase() == OSKPhaseWaitUI, "兜底不跨熄屏");
    start(NO, NO);
    EV(OSKLocked, OSKUserInactive); check(phase() == OSKPhaseWaitUser, "锁着放屏保、没人：不等超时");
    EV(OSKUIShown); check(keyboard(), "UIShown 说明有人");
    start(NO, NO);
    EV(OSKDisplayAsleep, OSKDisplayAwake); check(phase() == OSKPhaseWaitUser, "没锁屏的充电提示也不显示");
    EV(OSKUserActive); check(onlyButton(), "有人后显示按钮");
}

static void testLoginAndSetup(void) {
    start(YES, NO);
    check(phase() == OSKPhaseWaitUI, "登录窗口先等界面");
    EV(OSKUIShown); check(keyboard(), "登录界面出来显示");
    EV(OSKUIHidden); check(keyboard(), "登录窗口不理锁屏的 UIHidden");
    start(YES, NO);
    EV(OSKUIOverdue); check(keyboard(), "登录窗口超时兜底");
    start(YES, YES);
    check(onlyButton(), "Language Chooser 只有按钮");
    EV(OSKUserOpen); check(keyboard(), "按钮能开");
    EV(OSKUserClose, OSKUIShown); check(keyboard(), "出现登录界面就自动显示");

    start(NO, YES);
    check(onlyButton(), "设置助理默认只有按钮");
    focus(1); check(keyboard(), "进输入框弹出");
    focus(2); check(keyboard(), "换框不收");
    focus(0); check(!keyboard(), "离开就收");
    focus(1); EV(OSKUserClose); focus(1); check(!keyboard(), "收起后同框不弹");
    focus(0), focus(1); check(!keyboard(), "离开再回同框也不弹");
    focus(2); check(keyboard(), "别的框照弹");
    focus(0); EV(OSKUserOpen); focus(1), focus(0); check(keyboard(), "手动开的不自动收");
    EV(OSKUserClose); focus(1); check(keyboard(), "无焦点时收起，不拦下一个框");
    EV(OSKSetupEnded); check(onlyButton() && OSKVisContext(&s) == OSKContextDesktop, "设置完成换成桌面");
    focus(1); check(!keyboard(), "迟到的焦点不影响桌面");
}

// 随机乱序、丢失：不该显示时绝不显示；补救之后一定能用
static void testRandom(void) {
    BOOL hidden = YES, recovers = YES, opens = YES;
    srandom(1);
    for (int round = 0; round < 200000; round++) {
        s = (OSKVis){.login = random() & 1, .setup = random() & 1, .awake = YES, .present = random() & 1, .secureOpen = YES};
        for (int i = 0; i < 12; i++) {
            OSKVisStep(&s, (OSKVisEvent)(random() % (OSKUserClose + 1)), (NSUInteger)random() % 3);
            if (keyboard() && (!s.awake || !s.present)) hidden = NO;
            if (phase() == OSKPhaseShow && OSKVisContext(&s) == OSKContextSecure && !s.uiShown && !s.uiOverdue) hidden = NO;
        }
        EV(OSKDisplayAwake, OSKUserActive);
        if (phase() == OSKPhaseWaitUI) EV(OSKUIOverdue);
        if (phase() != OSKPhaseShow) recovers = NO;
        EV(OSKUserOpen);
        if (!keyboard()) opens = NO;
    }
    check(hidden, "随机：没亮屏、没人、界面没出来绝不显示");
    check(recovers, "随机：亮屏 + 有人 + 最多一次超时必显示");
    check(opens, "随机：之后按按钮必能打开");
}

int main(void) {
    testDesktopAndLock();
    testLostNotes();
    testLoginAndSetup();
    testRandom();
    printf("显示时机：%d 项，失败 %d\n", gTotal, gBad);
    return gBad != 0;
}
