// 键盘和浮动按钮：随机切换、动画完成回调乱序，停下来以后都必须在该在的地方。
// 窗口、动画时钟、触摸插件区域都是假的：不开窗口、不发按键
#define OSK_DOMAIN "com.refract.osk.test"
#import "osk.h"
#import <Carbon/Carbon.h>
#pragma clang diagnostic ignored "-Wincomplete-implementation"
#define CGEventPost(t, e) ((void)(t), (void)(e))
#define OSKMotion RealMotion
void RealMotion(NSTimeInterval seconds, void (^changes)(void), void (^done)(void));
#include "osk_motion.m"
#undef OSKMotion
#define main osk_main
#include "refract-osk.m"
#undef main
#define OSKMakePanel FakePanel
NSPanel *FakePanel(void);
#include "osk_launcher.m"
#undef OSKMakePanel

static int gBad, gTotal;
static void check(BOOL ok, const char *what) {
    gTotal++;
    if (ok) return;
    if (gBad++ < 20) printf("FAIL %s\n", what);
}

// ---- 假的动画时钟、区域、输入法 ----
static NSMutableArray *gDones;
void OSKMotion(NSTimeInterval seconds, void (^changes)(void), void (^done)(void)) {
    (void)seconds;
    changes();
    [gDones addObject:[done copy]];
}
static void fire(NSUInteger i) {
    void (^done)(void) = gDones[i];
    [gDones removeObjectAtIndex:i];
    done();
}
static void fireAny(void) { if (gDones.count) fire((NSUInteger)random() % gDones.count); }
static void drain(void) { while (gDones.count) fire(0); }

static NSRect gRegion[OSKRegionCount];
void OSKSetRegion(OSKRegion r, NSRect f) { gRegion[r] = f; }
void OSKRegionsStart(void) {}
void OSKHoldStart(void) {}
void OSKRegionsRefresh(BOOL force) { (void)force; }
void OSKRegionsClear(void) {}
BOOL OSKRotationSettling(void) { return NO; }
void OSKInputStart(void) {}
void OSKInputNoteKey(CGKeyCode code, CGEventFlags flags) { (void)code, (void)flags; }
void OSKInputNext(void (^done)(void)) { done(); }

// ---- 假窗口 ----
@interface Win : NSObject
@property NSRect frame;
@property BOOL isVisible, hasShadow, ignoresMouseEvents;
@property (getter=isOpaque) BOOL opaque;
@property NSInteger level;
@property CGFloat backingScaleFactor;
@property (strong, nonatomic) NSView *contentView;
@property (strong) NSScreen *screen;
@end
@implementation Win
- (instancetype)init { self = [super init]; _backingScaleFactor = 2; return self; }
- (void)setFrame:(NSRect)f display:(BOOL)d { (void)d; _frame = f; [self.contentView setFrameSize:f.size]; }
- (void)setFrameOrigin:(NSPoint)p { _frame.origin = p; }
- (void)orderFrontRegardless { _isVisible = YES; }
- (void)orderOut:(id)sender { (void)sender; _isVisible = NO; }
- (NSPoint)convertPointToScreen:(NSPoint)p { return NSMakePoint(p.x + _frame.origin.x, p.y + _frame.origin.y); }
- (NSInteger)windowNumber { return 1; }
- (void)performWindowDragWithEvent:(NSEvent *)e { (void)e; }
@end

static Win *gButtonWindow;          // 第一个建的面板是浮动按钮，第二个是 ✕
static BOOL gButtonInWindow, gFinger;
NSPanel *FakePanel(void) {
    Win *w = [Win new];
    if (!gButtonWindow) gButtonWindow = w;
    return (id)w;
}
@implementation OSKFloatButton (Test)
- (NSWindow *)window { return gButtonInWindow ? (id)gButtonWindow : nil; }
- (BOOL)tracking { return _tracking && gFinger; }
- (BOOL)isScrolling { return _scrolling; }
@end

// ---- 键盘 ----
@interface TestBoard : Board
@property (strong) Win *win;
@end
static NSRect fullAt(CGFloat y, NSInteger scale, CGFloat maxHeight) {
    NSSize z = keyboardSize(NSMakeSize(1024, 768), scale, maxHeight);
    return NSMakeRect(round(512 - z.width / 2), y, z.width, z.height);
}
@implementation TestBoard
- (NSWindow *)window { return (id)self.win; }
- (NSRect)padFrame { return NSMakeRect(714, 66, 294, 294); }
- (NSRect)frameForScale { return fullAt(60, self.scale, 768 * MAX_HEIGHT); }
- (NSRect)frameForPassword { return passwordFrame(NSMakeRect(0, 0, 1024, 768), self.scale); }
@end
@implementation Board (Test)
- (CGFloat)testStrip { return strip; }
- (BOOL)testAnimating { return animating; }
- (CALayer *)testStage { return stage; }
- (NSSize)testBuilt { return builtSize; }
- (NSRect)testDesktopFrame { return expanded; }
@end

static void setPref(NSString *key, id value) {
    static NSMutableDictionary *prefs;
    if (!prefs) prefs = [NSMutableDictionary new];
    prefs[key] = value;
    [OSKDefaults() setVolatileDomain:prefs forName:NSArgumentDomain];
}

static void boardSettled(TestBoard *b, const char *what) {
    CALayer *s = [b testStage];
    check([b testStrip] == 0 && ![b testAnimating], what);
    if (!b.open) {
        check(!b.win.isVisible, "收起后窗口不在");
        return;
    }
    check(b.win.isVisible && NSEqualRects(b.win.frame, [b shownFrame]), what);
    check(s.opacity == 1 && CATransform3DIsIdentity(s.transform), "不透明、不偏移");
    check(NSEqualSizes([b testBuilt], [b shownFrame].size), "图层尺寸");
    check(b.win.opaque == (!b.pad && b.scale == 2), "窗口 opaque");
    check(CGRectEqualToRect(s.frame, (CGRect){CGPointZero, b.win.frame.size}), "图层铺满窗口");
    check(s.animationKeys.count == 0, "没有残留动画");
}

static void testBoard(void) {
    setPref(@"Scale", @1);
    TestBoard *b = [[TestBoard alloc] initWithFrame:NSMakeRect(0, 0, 100, 100)];
    b.win = [Win new];
    b.win.contentView = b;
    [b rescale];
    __weak TestBoard *weak = b;
    b.onChange = ^{ OSKSetRegion(OSKRegionKeyboard, [weak regionFrame]); };

    [b setOpen:YES animated:YES];
    check(NSEqualRects(gRegion[OSKRegionKeyboard], [b shownFrame]) && !NSEqualRects(b.win.frame, [b shownFrame]),
          "动画途中：发给触摸插件的已经是终点");
    NSRect rest = [b shownFrame];
    check([b testStrip] == SLIDE && NSMaxY(b.win.frame) == NSMaxY(rest) && NSMinY(b.win.frame) == NSMinY(rest) - SLIDE,
          "滑动时窗口下面多出一条");
    check([b testStage].frame.size.height + SLIDE == b.win.frame.size.height, "滑动不裁");
    drain(), boardSettled(b, "打开到位");
    [b setOpen:NO animated:YES];
    check([b testStrip] == SLIDE && b.win.isVisible, "收起途中还在");
    [b setOpen:YES animated:YES];
    drain(), boardSettled(b, "收起中途反向");
    [b setOpen:NO animated:NO];
    boardSettled(b, "立刻收起");
    drain(), boardSettled(b, "过期回调");

    // 偏好从外面改了：显示着就换，收起着下次显示时换，没变不动
    [b setOpen:YES animated:YES], drain();
    setPref(@"Scale", @2);
    [b reload];
    check([b testAnimating], "改大小：淡出淡入");
    drain(), boardSettled(b, "改大小到位");
    check(NSWidth(b.win.frame) == 1024, "大档铺满屏宽");
    [b reload];
    check(![b testAnimating], "没变：不动");
    setPref(@"Scale", @1);
    [b setOpen:NO animated:NO], [b reload];
    check(!b.win.isVisible, "收起着改大小不弹出");

    // 输密码：矮一截、宽度不变；拖动各记各的
    [b setOpen:YES animated:NO], drain();
    NSRect desktop = [b shownFrame];
    [b setOpen:NO animated:NO];
    b.passwordEntry = YES;
    [b setOpen:YES animated:YES], drain(), boardSettled(b, "密码键盘到位");
    check(NSMaxY(b.win.frame) <= 768 * PASSWORD_MAX && NSWidth(b.win.frame) == NSWidth(desktop), "不挡密码框，宽度不变");
    [b setFullFrame:NSOffsetRect([b shownFrame], 10, 10)];
    check(NSEqualRects([b testDesktopFrame], desktop), "锁屏上拖动不影响桌面");
    [b setOpen:NO animated:NO];
    b.passwordEntry = NO;
    [b setOpen:YES animated:NO], drain();
    check(NSEqualRects(b.win.frame, desktop), "解锁后回到原位");

    for (int round = 0; round < 3000; round++) @autoreleasepool {
        for (long i = 0, n = 1 + random() % 8; i < n; i++) switch (random() % 11) {
        case 0: case 1: [b setOpen:YES animated:random() % 4 != 0]; break;
        case 2: case 3: [b setOpen:NO animated:random() % 3 != 0]; break;
        case 4: [b setPad:random() & 1]; break;
        case 5: case 6: setPref(@"Scale", @(random() % 3)), [b reload]; break;
        case 7: [b setFullFrame:NSOffsetRect([b fullFrame], 0, random() % 50)]; if (b.open) [b settle]; [b changed]; break;
        case 8:                                     // 锁屏、解锁：先收起再换（见 applyMode）
            [b setOpen:NO animated:random() & 1];
            b.passwordEntry = !b.passwordEntry;
            [b setPad:NO];
            break;
        default: fireAny();
        }
        drain(), boardSettled(b, "随机切换后到位");
        check(NSEqualRects(gRegion[OSKRegionKeyboard], b.open ? b.win.frame : NSZeroRect), "发出去的键盘区域 = 窗口");
    }
}

// ---- 浮动按钮 ----
@interface StubItem : NSObject
@end
@implementation StubItem
- (id)button { return nil; }
@end
static BOOL gCanScroll, gScrollRunning;
@interface TestLauncher : OSKLauncher
@end
@implementation TestLauncher
- (NSRect)visibleFrame { return NSMakeRect(0, 50, 1024, 690); }
- (void)makeStatusItem {}                           // 不往真的菜单栏里放图标
- (BOOL)startScrolling { return gScrollRunning = gCanScroll; }
- (void)stopScrolling { gScrollRunning = NO; }
@end
@implementation OSKLauncher (Test)
- (Win *)testWindow { return (id)_panel; }
- (Win *)testTarget { return (id)_targetPanel; }
- (OSKFloatButton *)testButton { return _button; }
- (BOOL)testFlying { return _flying; }
- (NSRect)testHome { return _buttonFrame; }
- (BOOL)testShown { return _shown; }
- (void)testDesktop:(id)item { _menuBar = YES, _item = item; }
@end

static double gTime = 100;
static NSEvent *mouse(NSEventType type, NSPoint p, double at) {
    return [NSEvent mouseEventWithType:type location:p modifierFlags:0 timestamp:at windowNumber:0 context:nil
                           eventNumber:0 clickCount:1 pressure:1];
}
static void down(OSKFloatButton *b, NSPoint p) { gFinger = YES; [b mouseDown:mouse(NSEventTypeLeftMouseDown, p, gTime += 5)]; }
static void drag(OSKFloatButton *b, NSPoint p) { [b mouseDragged:mouse(NSEventTypeLeftMouseDragged, p, gTime + 0.1)]; }
static void up(OSKFloatButton *b, NSPoint p) { gFinger = NO; [b mouseUp:mouse(NSEventTypeLeftMouseUp, p, gTime + 0.2)]; }

static void testButton(void) {
    __block int taps = 0;
    setPref(@"LauncherMode", @"both"), setPref(@"ButtonDrag", @"move");
    setPref(@"ButtonEdge", @1), setPref(@"ButtonAlong", @0.35);     // 右边；松手后写的偏好被这里盖住
    TestLauncher *l = [[TestLauncher alloc] initWithMenuBar:NO action:^{ taps++; } menu:nil];
    [l setSuppressed:NO animated:YES], drain();
    Win *w = [l testWindow];
    OSKFloatButton *b = [l testButton];
    const NSPoint c = {500, 300};
    const NSRect home = [l testHome], pad = NSMakeRect(714, 66, 294, 294), medium = NSMakeRect(92, 60, 840, 285),
                 wide = NSMakeRect(0, 60, 1024, 330);
    check(w.isVisible && NSEqualRects(w.frame, home) && b.stage.opacity == 1, "按钮出现");

    [l setKeyboardFrame:medium], drain();
    check(NSMinY(w.frame) >= NSMaxY(medium) && NSMinX(w.frame) == NSMinX(home), "全键盘：让到上方，还在同一边");
    [l setKeyboardFrame:pad], drain();
    check(!NSIntersectsRect(w.frame, pad), "数字小键盘：让到旁边");
    [l setKeyboardFrame:NSZeroRect], drain();
    check(NSEqualRects(w.frame, home), "收起后回原位");

    // 平移途中按住：窗口收成按钮大小；丢了抬起也会回位
    gButtonInWindow = YES;
    [l setKeyboardFrame:wide];
    check([l testFlying] && NSContainsRect(w.frame, home) && NSContainsRect(w.frame, [l testHome]), "平移窗口盖住全程");
    down(b, c);
    check(![l testFlying] && NSWidth(w.frame) == BUTTON_SIZE, "途中按住：停下收回");
    gFinger = NO;
    [l setKeyboardFrame:NSZeroRect], drain();
    check(NSEqualRects(w.frame, home), "丢了抬起也会回位");
    up(b, c), drain();

    // 主线程卡顿：手指已抬起、按钮开始让位后，积压的拖动和抬起才送到
    down(b, c), drag(b, NSMakePoint(412, 300));
    check(fabs(NSMinX(w.frame) - (NSMinX(home) - 88)) < 1 && NSWidth(w.frame) == BUTTON_SIZE, "正常拖动跟手");
    gFinger = NO;
    [l setKeyboardFrame:wide];
    check([l testFlying], "抬起还没处理：开始让位");
    NSRect mid = [l currentRect];
    drag(b, NSMakePoint(402, 300));
    check(![l testFlying] && NSWidth(w.frame) == BUTTON_SIZE && fabs(NSMinX(w.frame) - NSMinX(mid)) < 2, "迟到的拖动：先停住平移");
    up(b, NSMakePoint(402, 300)), drain();
    [l setKeyboardFrame:NSZeroRect], drain();
    check(NSWidth(w.frame) == BUTTON_SIZE && NSEqualRects(w.frame, [l testHome]), "收回大小、到位");

    // 摇杆：桌面上按下就拖 = 滚动，按钮不动；没有能滚的窗口就挪位置；松手事件丢了由 cancelPress 收尾
    OSKSetShielded(NO);
    [l testDesktop:nil];
    setPref(@"ButtonDrag", @"scroll");
    [l reload], drain();
    gCanScroll = YES;
    NSRect was = w.frame;
    int before = taps;
    down(b, c), drag(b, NSMakePoint(500, 360));
    check(b.isScrolling && gScrollRunning && b.push.y == 60 && NSEqualRects(w.frame, was), "摇杆滚动，按钮不动");
    up(b, NSMakePoint(500, 360)), drain();
    check(!b.isScrolling && !gScrollRunning && taps == before && NSEqualRects(w.frame, was), "松手停止，不算点按");
    down(b, c), drag(b, NSMakePoint(500, 360));
    [b cancelPress], drain();
    check(!gScrollRunning && !b.isScrolling, "丢了松手：照常收尾");
    [l setKeyboardFrame:wide];
    down(b, c), drag(b, NSMakePoint(500, 360)), up(b, c), drain();
    check(NSEqualRects(w.frame, [l testHome]) && NSMinY(w.frame) >= NSMaxY(wide), "让位途中当摇杆推过：松手后接着去终点");
    [l setKeyboardFrame:NSZeroRect], drain();
    down(b, c), drag(b, NSMakePoint(500, 360));
    [l setSuppressed:YES animated:YES], drain();
    check(!gScrollRunning && !w.isVisible, "滚动途中熄屏：停下");
    check(!b.isScrolling && NSEqualPoints(b.push, NSZeroPoint), "没等到松手也已经作废");
    up(b, c), drain();
    check(taps == before, "迟到的松手不算点按");
    [l setSuppressed:NO animated:YES], drain();
    down(b, c), [l setSuppressed:YES animated:YES], up(b, c), [l setSuppressed:NO animated:YES], drain();
    check(taps == before, "按着时熄屏再松手：不开关键盘");
    down(b, c), [l setSuppressed:YES animated:YES], [b holdFired], drag(b, NSMakePoint(400, 300)), drain();
    check(![l testTarget].isVisible && !w.isVisible, "熄屏后到点的长按、拖动不再冒出 ✕");
    up(b, c), [l setSuppressed:NO animated:YES], drain();
    down(b, c), up(b, c), drain();
    check(taps == before + 1, "之后照常能点");
    before = taps;
    gCanScroll = NO;
    down(b, c), drag(b, NSMakePoint(400, 300));
    check(!b.isScrolling && NSMinX(w.frame) < NSMinX(was) - 50, "没有能滚的窗口：挪位置");
    up(b, NSMakePoint(400, 300)), drain();
    down(b, c), [b holdFired];
    check([l testTarget].isVisible, "按住不动：拿起来，出现 ✕");
    up(b, c), drain();
    check(![l testTarget].isVisible && taps == before, "放下：✕ 收起，不算点按");

    // 拖到 ✕：没有菜单栏图标时不能藏；有就藏，写偏好；锁屏上仍然有按钮
    setPref(@"ButtonDrag", @"move"), [l reload], drain();
    #define DRAG_TO_TARGET() do { \
        down(b, c), drag(b, NSMakePoint(490, 300)); \
        NSRect t = [l testTarget].frame, f = w.frame; \
        drag(b, NSMakePoint(490 + NSMidX(t) - NSMidX(f), 300 + NSMidY(t) - NSMidY(f))); \
        up(b, c), drain(); } while (0)
    DRAG_TO_TARGET();
    check(w.isVisible && l.buttonEnabled && ![l testTarget].isVisible, "没有别的入口：不能藏");
    [l testDesktop:[StubItem new]];
    DRAG_TO_TARGET();
    check([[[OSKDefaults() persistentDomainForName:@OSK_DOMAIN] objectForKey:@"LauncherMode"] isEqual:@"menubar"], "藏起：写偏好");
    setPref(@"LauncherMode", @"menubar");           // 参数域盖住了刚写的值，补上再重读
    [l reload], drain();
    check(!w.isVisible && !l.buttonEnabled && CGRectIsEmpty(gRegion[OSKRegionButton]), "藏起");
    l.locked = YES, drain();
    check(w.isVisible, "锁屏上一定有按钮");
    down(b, c), drag(b, NSMakePoint(450, 300));
    check(![l testTarget].isVisible, "锁屏上不给藏");
    up(b, c), drain();
    l.locked = NO, drain();
    check(!w.isVisible, "解锁后还是藏着");
    setPref(@"LauncherMode", @"both");
    [l reload], drain();
    check(w.isVisible && NSEqualRects(w.frame, [l testHome]), "叫回来");
    OSKSetShielded(YES);
    down(b, c), drag(b, NSMakePoint(450, 300));
    check(![l testTarget].isVisible, "设置助理里不给藏");
    up(b, c), drain();
    OSKSetShielded(NO);

    for (int round = 0; round < 3000; round++) @autoreleasepool {
        for (long i = 0, n = 1 + random() % 8; i < n; i++) switch (random() % 9) {
        case 0: [l setKeyboardFrame:random() & 1 ? medium : wide]; break;
        case 1: [l setKeyboardFrame:NSZeroRect]; break;
        case 2: [l setKeyboardShown:random() & 1]; break;
        case 3: [l setSuppressed:random() & 1 animated:random() & 1]; break;
        case 4: [l screenChanged]; break;
        case 5: if (w.isVisible) { down(b, c); if (random() & 1) drag(b, NSMakePoint(random() % 1000, 300)); up(b, c); } break;
        case 6: setPref(@"LauncherMode", random() & 1 ? @"both" : @"menubar"), [l reload]; break;
        case 7: setPref(@"ButtonDrag", random() & 1 ? @"move" : @"scroll"), gCanScroll = random() & 1, [l reload]; break;
        default: fireAny();
        }
        drain();
        check([l testShown] == w.isVisible && NSEqualRects(gRegion[OSKRegionButton], [l testShown] ? w.frame : NSZeroRect), "按钮显示与区域一致");
        check(![l testTarget].isVisible && !gScrollRunning, "没有残留的 ✕ 和滚动");
        if (![l testShown]) continue;
        check(NSEqualRects(w.frame, [l testHome]) && NSWidth(w.frame) == BUTTON_SIZE, "按钮窗口收回、到位");
        check(b.stage.opacity == 1 && CGPointEqualToPoint(b.stage.position, CGPointZero), "按钮不透明、无偏移");
    }
}

int main(void) {
    @autoreleasepool {
        gDones = [NSMutableArray new];
        srandom(7);
        [OSKDefaults() removePersistentDomainForName:@OSK_DOMAIN];      // 上次中途退出留下的
        testBoard();
        testButton();
        [OSKDefaults() removePersistentDomainForName:@OSK_DOMAIN];
        printf("键盘与按钮：%d 项，失败 %d\n", gTotal, gBad);
    }
    return gBad != 0;
}
