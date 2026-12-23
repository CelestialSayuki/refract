// 启动按钮：登录后在菜单栏放一个键盘图标（NSStatusItem，点一下显示/收起；右键或按住 ⌃ 点选大小），桌面上再常驻
// 一个浮动圆按钮，两个都能显示/收起键盘。登录窗口、设置助理、锁屏没有菜单栏按钮，键盘收起后只留浮动圆按钮。
// 浮动圆按钮：半透明、可拖动（移动超过 OSK_SLOP 才算拖，否则算点按）、松手吸到最近的屏幕边、位置记在偏好里，
// 换屏幕/转屏后按记下的"哪条边 + 沿边比例"直接放回可见区内（转屏时在黑场下完成，不做位移动画）。
// 键盘显示期间按钮让到键盘旁边或上方的可见区里（同一条边、同一比例），键盘弹出/收起/拖动后跟着平移，不挡键。
// 菜单栏按钮看不见时（建不出来、登录窗口、锁屏）浮动按钮是唯一入口。auto 模式下按通知判断菜单栏是否可见
// （状态栏窗口遮挡状态变化、切空间、切 App、屏幕参数变化），不轮询；转屏中和刚转完、屏幕参数刚变时先不判断，
// 免得重配置途中的遮挡变化让按钮闪现。
// 浮动按钮显示时把它停放的位置发给触摸插件（OSKSetRegion），按下即按左键，慢慢点、按住拖都跟手。
//
// 偏好（defaults write com.refract.osk …）：
//   LauncherMode  both（默认：菜单栏按钮和浮动按钮都在）| auto（以前的默认：菜单栏按钮看不见时才出浮动按钮）
//                 | button（只用浮动按钮）| menubar（有菜单栏按钮就不出浮动按钮）
//   ButtonWhileKeyboardShown  键盘显示期间浮动按钮也留着（桌面默认 YES，按钮让到键盘旁边；登录窗口、设置助理默认 NO：
//                 键盘一直在，上面有收起键，收起后才出按钮）
//   ButtonDrag    move（默认：拖动即挪位置）| scroll（当摇杆用：按下拖动 = 滚动按钮下面那个 App 的窗口，离按下处越远越快；
//                 按住不动 HOLD_TO_MOVE 秒后再拖 = 挪位置）
//   ButtonScrollSpeed  摇杆滚动的倍率（默认 1，0.25–3）
// 挪位置时屏幕下方出现一个 ✕，把按钮拖上去松手就藏起来（LauncherMode 改成 menubar），之后从菜单栏图标打开键盘；
// 菜单栏图标的右键菜单里能把它叫回来。
// 改完执行 notifyutil -p com.refract.osk.config 立即生效
#import "osk.h"
#include <notify.h>

#define BUTTON_SIZE 56.0        // 浮动按钮直径（点），手指好按
#define BUTTON_MARGIN 8.0       // 吸边后离屏幕可见区边缘的距离
#define HOLD_TO_MOVE 0.45       // 摇杆方式下按住不动这么久（秒）转成挪位置
#define TARGET_SIZE 72.0        // "拖到这里隐藏"的圆的直径
#define TARGET_REACH 74.0       // 按钮中心离圆心不超过这么远就算拖到了
#define SCROLL_MAX 2600.0       // 摇杆推到底的滚动速度（点/秒，倍率 1）
#define SCROLL_THROW 110.0      // 手指离按下处这么远算推到底

static BOOL animationsOn(void) {     // 系统"减弱动态效果"打开时不做平移动画
    return !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
}
enum { EDGE_LEFT, EDGE_RIGHT, EDGE_BOTTOM, EDGE_TOP };

@interface OSKFloatButton : NSView
@property (copy) void (^onTap)(void);
@property (copy) void (^onMoveBegan)(void);    // 开始挪位置（出"隐藏"目标）
@property (copy) void (^onMoved)(void);        // 挪动中
@property (copy) void (^onDragEnd)(void);      // 挪完松手
@property BOOL scrolls;                        // 拖动当摇杆用（ButtonDrag = scroll）
@property (copy) BOOL (^onScrollBegan)(void);  // 返回 NO：下面没有能滚动的窗口
@property (copy) void (^onScrollEnded)(void);
@property (readonly) NSPoint push;             // 摇杆当前的偏移（点，y 向上）
@property (copy) NSRect (^limit)(void);        // 拖动时限制在这个屏幕矩形里
@property (readonly) BOOL tracking;            // 手指正按着（拖动中不从外面挪窗口）
@end

@implementation OSKFloatButton {
    CALayer *_disc, *_glyph;
    NSPoint _start, _origin;    // 按下那一刻的指针位置（事件自带的位置）、窗口原点（屏幕坐标）
    BOOL _tracking, _dragging;
    BOOL _moving, _scrolling;   // 已进入挪位置 / 正在当摇杆滚动
    NSTimer *_hold;
    CGRect _glyphFrame;
    BOOL _viaRight;             // 这次按下是右键（插件在区域外的长按会变成右键）
}

- (instancetype)initWithFrame:(NSRect)frame {
    if ((self = [super initWithFrame:frame])) {
        CALayer *root = [CALayer layer];
        self.layer = root;
        self.wantsLayer = YES;
        _disc = [CALayer layer];
        _disc.frame = CGRectMake(0, 0, BUTTON_SIZE, BUTTON_SIZE);
        _disc.cornerRadius = BUTTON_SIZE / 2;
        _disc.borderWidth = 1;
        CGColorRef rim = CGColorCreateSRGB(1, 1, 1, 0.18);         // 一圈细亮边：深色背景上也看得出轮廓
        _disc.borderColor = rim;
        CGColorRelease(rim);
        [root addSublayer:_disc];
        _glyph = [CALayer layer];
        [_disc addSublayer:_glyph];
        [self setPressed:NO animated:NO];
    }
    return self;
}

- (void)viewDidMoveToWindow {
    [super viewDidMoveToWindow];
    CGFloat scale = self.window.backingScaleFactor ?: 2;
    // 图标同菜单栏按钮：SF Symbol "keyboard"，白色
    NSImageSymbolConfiguration *c = [[NSImageSymbolConfiguration configurationWithPointSize:20 weight:NSFontWeightRegular]
        configurationByApplyingConfiguration:[NSImageSymbolConfiguration
            configurationWithPaletteColors:@[[NSColor colorWithWhite:0.96 alpha:1]]]];
    NSImage *icon = [[NSImage imageWithSystemSymbolName:@"keyboard" accessibilityDescription:nil]
        imageWithSymbolConfiguration:c];
    NSSize z = icon.size;
    _disc.borderWidth = 1 / scale;
    _glyph.contentsScale = [icon recommendedLayerContentsScale:scale];
    _glyph.contents = [icon layerContentsForContentsScale:_glyph.contentsScale];
    _glyph.frame = CGRectMake(round((BUTTON_SIZE - z.width) / 2 * scale) / scale,
                              round((BUTTON_SIZE - z.height) / 2 * scale) / scale, z.width, z.height);
    _glyphFrame = _glyph.frame;
}

- (BOOL)tracking { return _tracking; }
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }

// 按下：底色加深并缩到 0.97（立即）；松开 150 ms 缓回
- (void)setPressed:(BOOL)pressed animated:(BOOL)animated {
    [CATransaction begin];
    [CATransaction setDisableActions:!animated];
    [CATransaction setAnimationDuration:0.15];
    [CATransaction setAnimationTimingFunction:[CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut]];
    CGColorRef fill = CGColorCreateSRGB(0.11, 0.11, 0.12, pressed ? 0.82 : 0.62);
    _disc.backgroundColor = fill;
    CGColorRelease(fill);
    _disc.transform = pressed ? CATransform3DMakeScale(0.97, 0.97, 1) : CATransform3DIdentity;
    [CATransaction commit];
}

- (void)mouseDown:(NSEvent *)e {
    _viaRight = NO;
    _start = OSKEventScreenLocation(e);
    _origin = self.window.frame.origin;
    _tracking = YES;
    _dragging = _scrolling = NO;
    _moving = !self.scrolls;
    _push = NSZeroPoint;
    [self setPressed:YES animated:NO];
    [_hold invalidate];
    _hold = nil;
    if (self.scrolls) {
        __weak OSKFloatButton *weakSelf = self;
        _hold = [NSTimer scheduledTimerWithTimeInterval:HOLD_TO_MOVE repeats:NO block:^(NSTimer *t) { [weakSelf holdFired]; }];
    }
}

// 摇杆方式下按住不动够久：放大一点表示"拿起来了"，之后拖动是挪位置
- (void)holdFired {
    _hold = nil;
    if (!_tracking || _scrolling || _moving) return;
    if (!(NSEvent.pressedMouseButtons & 3)) return;
    _moving = YES;
    [self scaleTo:1.12];
    if (self.onMoveBegan) self.onMoveBegan();
}

- (void)scaleTo:(CGFloat)k {
    [CATransaction begin];
    [CATransaction setAnimationDuration:0.15];
    _disc.transform = CATransform3DMakeScale(k, k, 1);
    [CATransaction commit];
}

// 图标跟着手指偏一点，像推摇杆
- (void)leanGlyph:(NSPoint)d animated:(BOOL)animated {
    CGFloat len = hypot(d.x, d.y), k = len > 0 ? MIN(len, SCROLL_THROW) / SCROLL_THROW * 13 / len : 0;
    [CATransaction begin];
    [CATransaction setDisableActions:!animated];
    [CATransaction setAnimationDuration:0.18];
    _glyph.frame = CGRectOffset(_glyphFrame, d.x * k, d.y * k);
    [CATransaction commit];
}

- (void)mouseDragged:(NSEvent *)e {
    if (!_tracking) return;
    NSPoint p = OSKEventScreenLocation(e);
    CGFloat dx = p.x - _start.x, dy = p.y - _start.y;
    if (_scrolling) {
        _push = NSMakePoint(dx, dy);
        [self leanGlyph:_push animated:NO];
        return;
    }
    if (!_dragging && hypot(dx, dy) < OSK_SLOP) return;
    if (!_moving) {
        [_hold invalidate];
        _hold = nil;
        if (self.onScrollBegan && self.onScrollBegan()) {
            _scrolling = YES;
            _push = NSMakePoint(dx, dy);
            return;
        }
        _moving = YES;              // 下面没有窗口可滚：照旧挪位置
        if (self.onMoveBegan) self.onMoveBegan();
    } else if (!_dragging && !self.scrolls && self.onMoveBegan) {
        self.onMoveBegan();
    }
    _dragging = YES;
    NSRect limit = self.limit ? self.limit() : NSZeroRect;
    NSPoint o = NSMakePoint(_origin.x + dx, _origin.y + dy);
    if (!NSIsEmptyRect(limit)) {
        o.x = MIN(MAX(o.x, NSMinX(limit)), NSMaxX(limit) - BUTTON_SIZE);
        o.y = MIN(MAX(o.y, NSMinY(limit)), NSMaxY(limit) - BUTTON_SIZE);
    }
    [self.window setFrameOrigin:o];
    if (self.onMoved) self.onMoved();
}

- (void)mouseUp:(NSEvent *)e {
    if (!_tracking || _viaRight) return;
    [self finishPress];
}

- (void)finishPress {
    _tracking = NO;
    [_hold invalidate];
    _hold = nil;
    [self setPressed:NO animated:YES];
    if (_scrolling) {
        _scrolling = NO;
        _push = NSZeroPoint;
        [self leanGlyph:NSZeroPoint animated:YES];
        if (self.onScrollEnded) self.onScrollEnded();
    } else if (_dragging || (self.scrolls && _moving)) {
        if (self.onDragEnd) self.onDragEnd();
    } else if (self.onTap) {
        self.onTap();
    }
    _dragging = NO;
}

// 松开事件丢了（滚动的定时器发现手指已经不按着）：照常收尾
- (void)cancelPress {
    if (!_tracking) return;
    _viaRight = NO;
    [self finishPress];
}

// 右键当左键用（兜底：插件没拿到区域、按在区域外长按时出的是右键单击）
- (void)rightMouseDown:(NSEvent *)e {
    if (_tracking) return;
    [self mouseDown:e];
    _viaRight = YES;
}
- (void)rightMouseDragged:(NSEvent *)e {
    if (_viaRight) [self mouseDragged:e];
}
- (void)rightMouseUp:(NSEvent *)e {
    if (!_tracking || !_viaRight) return;
    _viaRight = NO;
    [self finishPress];
}

- (BOOL)isAccessibilityElement { return YES; }
- (NSAccessibilityRole)accessibilityRole { return NSAccessibilityButtonRole; }
- (NSString *)accessibilityLabel { return OSKTr(@"On-screen keyboard", @"Clavier à l’écran", @"屏幕键盘"); }
- (NSString *)accessibilityHelp {
    return OSKTr(@"Show or hide the on-screen keyboard", @"Afficher ou masquer le clavier à l’écran", @"显示或收起屏幕键盘");
}
- (BOOL)accessibilityPerformPress {
    if (self.onTap) self.onTap();
    return YES;
}
@end

// ---- "拖到这里隐藏"：屏幕下方的 ✕ ----
@interface OSKHideTarget : NSView
@property (nonatomic) BOOL hot;
@end
@implementation OSKHideTarget
- (void)setHot:(BOOL)hot {
    if (hot == _hot) return;
    _hot = hot;
    [self setNeedsDisplay:YES];
}
- (void)drawRect:(NSRect)dirty {
    NSRect r = NSInsetRect(self.bounds, _hot ? 1 : 7, _hot ? 1 : 7);
    [(_hot ? [NSColor.systemRedColor colorWithAlphaComponent:0.92] : [NSColor colorWithWhite:0.11 alpha:0.72]) setFill];
    NSBezierPath *disc = [NSBezierPath bezierPathWithOvalInRect:r];
    [disc fill];
    [[NSColor colorWithWhite:1 alpha:0.22] setStroke];
    [disc stroke];
    NSBezierPath *x = [NSBezierPath bezierPath];
    CGFloat a = _hot ? 11 : 9, cx = NSMidX(r), cy = NSMidY(r);
    [x moveToPoint:NSMakePoint(cx - a, cy - a)];
    [x lineToPoint:NSMakePoint(cx + a, cy + a)];
    [x moveToPoint:NSMakePoint(cx - a, cy + a)];
    [x lineToPoint:NSMakePoint(cx + a, cy - a)];
    x.lineWidth = 3;
    x.lineCapStyle = NSLineCapStyleRound;
    [NSColor.whiteColor setStroke];
    [x stroke];
}
@end

typedef NS_ENUM(int, OSKLauncherMode) { OSKModeBoth, OSKModeAuto, OSKModeButton, OSKModeMenuBar };
#define SCREEN_QUIET 0.5        // 秒：屏幕参数变了之后这么久内不判断菜单栏是否可见（auto 模式）
#define MOVE_DURATION 0.22      // 秒：吸边、给键盘让位的平移

@implementation OSKLauncher {
    void (^_action)(void);
    NSMenu *(^_menu)(void);
    NSStatusItem *_item;
    NSImage *_icon, *_iconShown;
    NSPanel *_panel;
    OSKFloatButton *_button;
    OSKLauncherMode _mode;
    BOOL _menuBarVisible;       // 最近一次判断：菜单栏按钮看得见（只有 auto 模式用）
    BOOL _keepWhileShown;
    NSRect _buttonFrame;        // 浮动按钮的停放位置（平移动画的终点），发给触摸插件的就是它
    NSRect _placedIn;           // 上次摆放时的屏幕可见区：变了说明换了屏幕/转了屏，直接放不做动画
    CFAbsoluteTime _quietUntil; // 屏幕参数刚变：到这时之前不判断菜单栏是否可见
    BOOL _menuBar, _observing;
    NSPanel *_targetPanel;      // 挪位置时的"隐藏"目标
    OSKHideTarget *_target;
    NSTimer *_scrollTimer;      // 摇杆滚动中
    CFAbsoluteTime _scrollLast;
    CGPoint _scrollAt;          // 滚动事件发往的位置（左上角原点）
    double _restX, _restY;      // 不足一点的余量，慢推也能动
}

static OSKLauncherMode modeFromDefaults(void) {
    NSString *mode = [OSKDefaults() stringForKey:@"LauncherMode"];
    if ([mode isEqualToString:@"auto"]) return OSKModeAuto;
    if ([mode isEqualToString:@"button"]) return OSKModeButton;
    if ([mode isEqualToString:@"menubar"]) return OSKModeMenuBar;
    return OSKModeBoth;         // 没设或不认识的值
}

- (instancetype)initWithMenuBar:(BOOL)menuBar action:(void (^)(void))action menu:(NSMenu *(^)(void))menu {
    if ((self = [super init])) {
        _action = [action copy];
        _menu = [menu copy];
        _menuBar = menuBar;
        [self readDefaults];
        // auto 模式刚登录时菜单栏可能还没画出来，给它一秒，免得浮动按钮先闪一下；其余推迟到下一轮，
        // 等主程序设好键盘的初始显示状态再决定要不要出浮动按钮
        [self performSelector:@selector(evaluate) withObject:nil afterDelay:[self tracksMenuBar] ? 1.0 : 0];
    }
    return self;
}

- (void)readDefaults {
    NSUserDefaults *d = OSKDefaults();
    _mode = modeFromDefaults();
    // 没设时：桌面（有菜单栏）默认留着；登录窗口、设置助理键盘常驻、上面有收起键，默认不留
    _keepWhileShown = [d objectForKey:@"ButtonWhileKeyboardShown"] ? [d boolForKey:@"ButtonWhileKeyboardShown"] : _menuBar;
    _button.scrolls = [self dragScrolls];
    if (_menuBar && _mode != OSKModeButton && !_item) [self makeStatusItem];
    if (_mode == OSKModeButton && _item) {
        [NSStatusBar.systemStatusBar removeStatusItem:_item];
        _item = nil;
    }
    if ([self tracksMenuBar] && !_observing) {
        _observing = YES;
        NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
        [nc addObserver:self selector:@selector(occlusionChanged:) name:NSWindowDidChangeOcclusionStateNotification
                 object:nil];
        NSNotificationCenter *wc = NSWorkspace.sharedWorkspace.notificationCenter;
        [wc addObserver:self selector:@selector(workspaceChanged:) name:NSWorkspaceActiveSpaceDidChangeNotification
                 object:nil];
        [wc addObserver:self selector:@selector(workspaceChanged:) name:NSWorkspaceDidActivateApplicationNotification
                 object:nil];
    }
}

// 登录窗口、设置助理、锁屏上没有要滚动的内容，拖动一律是挪位置
- (BOOL)dragScrolls {
    return _menuBar && !_locked && [[OSKDefaults() stringForKey:@"ButtonDrag"] isEqualToString:@"scroll"];
}

- (void)reload {
    [self readDefaults];
    [self setKeyboardShown:_keyboardShown];     // 新建的菜单栏图标也画对样子
    if ([self tracksMenuBar]) [self evaluateSoon];
}

- (BOOL)buttonEnabled { return _mode != OSKModeMenuBar; }
- (void)setButtonEnabled:(BOOL)on {
    [OSKDefaults() setObject:on ? @"both" : @"menubar" forKey:@"LauncherMode"];
    [self reload];
    notify_post("com.refract.osk.changed");     // 设置 App 开着时跟着更新
}

// 只有 auto 模式、且真有菜单栏按钮时，浮动按钮的去留取决于菜单栏是否可见
- (BOOL)tracksMenuBar {
    return _mode == OSKModeAuto && _item;
}

- (void)makeStatusItem {
    _item = [NSStatusBar.systemStatusBar statusItemWithLength:NSSquareStatusItemLength];
    NSStatusBarButton *button = _item.button;
    if (!button) {
        [NSStatusBar.systemStatusBar removeStatusItem:_item];
        _item = nil;
        return;
    }
    _item.autosaveName = @"refract-osk";
    NSString *name = OSKTr(@"On-screen keyboard", @"Clavier à l’écran", @"屏幕键盘");
    _icon = [NSImage imageWithSystemSymbolName:@"keyboard" accessibilityDescription:name];
    _iconShown = [NSImage imageWithSystemSymbolName:@"keyboard.fill" accessibilityDescription:name] ?: _icon;  // 键盘显示中：实心
    button.image = _icon;
    button.toolTip = name;
    button.target = self;
    button.action = @selector(statusClicked:);
    [button sendActionOn:NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp];
}

// 点一下显示/收起；右键（或按住 ⌃ 点）弹出菜单（选大小）
- (void)statusClicked:(id)sender {
    NSEvent *e = NSApp.currentEvent;
    NSMenu *m = (e.type == NSEventTypeRightMouseUp || (e.modifierFlags & NSEventModifierFlagControl)) && _menu ? _menu() : nil;
    if (!m) {
        _action();
        return;
    }
    NSStatusBarButton *b = _item.button;
    [m popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, b.bounds.size.height + 4) inView:b];
}

- (void)setKeyboardShown:(BOOL)shown {
    _keyboardShown = shown;
    _item.button.image = shown ? _iconShown : _icon;
    [self update];
}

// 键盘停靠位置变了（弹出、收起、拖动松手、屏幕变了）：按钮挪到不挡键的地方。同一屏幕上跟着键盘平移，
// 换屏幕/转屏时直接放（见 placeAllowingAnimation:）
- (void)setKeyboardFrame:(NSRect)frame {
    if (NSEqualRects(frame, _keyboardFrame)) return;
    _keyboardFrame = frame;
    if (_panel.isVisible && !_button.tracking) [self placeAllowingAnimation:YES];
}

- (void)setLocked:(BOOL)locked {
    _locked = locked;
    _button.scrolls = [self dragScrolls];
    [self update];
}

- (void)occlusionChanged:(NSNotification *)n {
    if (_item && n.object == _item.button.window) [self evaluateSoon];
}

- (void)workspaceChanged:(NSNotification *)n {     // 切空间、切 App（全屏 App 会收起菜单栏）
    [self evaluateSoon];
}

- (void)evaluateSoon {          // 菜单栏滑进滑出有动画：等它停下再判断，也把一串通知合成一次
    [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(evaluate) object:nil];
    [self performSelector:@selector(evaluate) withObject:nil afterDelay:0.3];
}

- (void)evaluate {
    if ([self tracksMenuBar]) {
        // 转屏中、刚转完、屏幕参数刚变：遮挡状态还在变（遮罩、重配置），这时判断会让按钮闪现，等安定了再看
        if (OSKRotationSettling() || CFAbsoluteTimeGetCurrent() < _quietUntil) {
            [self evaluateSoon];
            return;
        }
        NSWindow *w = _item.button.window;
        NSScreen *screen = w.screen;
        _menuBarVisible = _item.isVisible && w && screen && (w.occlusionState & NSWindowOcclusionStateVisible) &&
                          NSIntersectsRect(w.frame, screen.frame);
    }
    [self update];
}

- (BOOL)wantButton {
    if (_keyboardShown && !_keepWhileShown) return NO;
    if (_locked || !_item) return YES;      // 锁屏、没有菜单栏按钮（登录窗口、设置助理、建不出来）：只能靠浮动按钮
    switch (_mode) {
    case OSKModeMenuBar: return NO;
    case OSKModeAuto: return !_menuBarVisible;
    default: return YES;                    // both、button
    }
}

- (void)update {
    if (![self wantButton]) {
        [_panel orderOut:nil];
        OSKSetRegion(OSKRegionButton, NSZeroRect);
        return;
    }
    BOOL wasVisible = _panel.isVisible;
    [self ensurePanel];
    if (!wasVisible) [self placeAllowingAnimation:NO];
    [_panel orderFrontRegardless];
    if (_locked && self.onShowWhileLocked) self.onShowWhileLocked(_panel);
    OSKSetRegion(OSKRegionButton, _buttonFrame);
}

- (void)setButtonFrame:(NSRect)frame {
    _buttonFrame = frame;
    if (_panel.isVisible) OSKSetRegion(OSKRegionButton, frame);
}

- (void)applyLevel {
    _panel.level = OSKPanelLevel();
}

- (void)ensurePanel {
    if (_panel) return;
    _panel = OSKMakePanel();
    _panel.hasShadow = NO;          // 圆按钮自己有半透明底和细亮边
    _button = [[OSKFloatButton alloc] initWithFrame:NSMakeRect(0, 0, BUTTON_SIZE, BUTTON_SIZE)];
    __weak OSKLauncher *weakSelf = self;
    _button.onTap = ^{
        OSKLauncher *s = weakSelf;
        if (s) s->_action();
    };
    _button.scrolls = [self dragScrolls];
    _button.onMoveBegan = ^{ [weakSelf showTarget]; };
    _button.onMoved = ^{ [weakSelf trackTarget]; };
    _button.onDragEnd = ^{ [weakSelf dropped]; };
    _button.onScrollBegan = ^BOOL { return [weakSelf startScrolling]; };
    _button.onScrollEnded = ^{ [weakSelf stopScrolling]; };
    _button.limit = ^NSRect { return [weakSelf visibleFrame]; };   // 拖动时哪都能去，松手再避开键盘
    _panel.contentView = _button;
    [_panel setFrame:NSMakeRect(0, 0, BUTTON_SIZE, BUTTON_SIZE) display:NO];
    _buttonFrame = _panel.frame;
}

- (NSRect)visibleFrame {
    NSScreen *screen = _panel.screen ?: NSScreen.screens.firstObject;
    return screen.visibleFrame;
}

// 按钮能停的区域：屏幕可见区；键盘显示（且按钮留着）时去掉键盘占的部分。数字小键盘（不到半个屏宽）用它旁边整屏高
// 的一条（取宽的一边）：按钮在底边时仍贴底边，不会被抬到屏幕中部、靠近居中的密码框。全键盘用上方的整块（小、中两档
// 旁边只剩窄窄一条，按钮会只能上下动），上方放不下（键盘被拖得很高）就用下方，都放不下才和键盘重叠
- (NSRect)usableFrame {
    NSRect vf = [self visibleFrame], kb = _keyboardFrame;  // 收起时主程序已设成 NSZeroRect
    if (NSIsEmptyRect(vf) || NSIsEmptyRect(kb) || !NSIntersectsRect(vf, kb)) return vf;
    CGFloat need = BUTTON_SIZE + 2 * BUTTON_MARGIN;
    if (NSWidth(kb) < NSWidth(vf) / 2) {
        NSRect left = vf, right = vf;
        left.size.width = MAX(0, NSMinX(kb) - NSMinX(vf));
        right.origin.x = MIN(NSMaxX(vf), NSMaxX(kb));
        right.size.width = NSMaxX(vf) - NSMinX(right);
        NSRect side = NSWidth(left) >= NSWidth(right) ? left : right;
        if (NSWidth(side) >= need) return side;
    }
    NSRect above = vf;
    above.origin.y = MAX(NSMinY(vf), NSMaxY(kb));
    above.size.height = NSMaxY(vf) - NSMinY(above);
    if (NSHeight(above) >= need) return above;
    NSRect below = vf;
    below.size.height = MIN(NSMaxY(vf), NSMinY(kb)) - NSMinY(vf);
    if (NSHeight(below) >= need) return below;
    return vf;
}

// 记下的位置 = 哪条边 + 沿边的比例（0–1），换分辨率、转屏、键盘弹出后照样落在可停区域里
- (NSRect)frameForEdge:(NSInteger)edge along:(double)t in:(NSRect)vf {
    NSRect inner = NSInsetRect(vf, BUTTON_MARGIN, BUTTON_MARGIN);
    t = MIN(MAX(t, 0), 1);
    CGFloat x = NSMinX(inner) + t * MAX(0, NSWidth(inner) - BUTTON_SIZE);
    CGFloat y = NSMinY(inner) + t * MAX(0, NSHeight(inner) - BUTTON_SIZE);
    switch (edge) {
    case EDGE_LEFT: x = NSMinX(inner); break;
    case EDGE_BOTTOM: y = NSMinY(inner); break;
    case EDGE_TOP: y = NSMaxY(inner) - BUTTON_SIZE; break;
    default: x = NSMaxX(inner) - BUTTON_SIZE; break;
    }
    return NSMakeRect(round(x), round(y), BUTTON_SIZE, BUTTON_SIZE);
}

// 挪到 target：先把终点发给触摸插件（动画途中手指落在终点照样按住）。不做动画时用零时长的动画组顶掉进行中的
// 平移，免得它跑完又把窗口拉回旧终点
- (void)moveTo:(NSRect)target animated:(BOOL)animated {
    if (NSEqualRects(target, _buttonFrame) && NSEqualRects(_panel.frame, target)) return;
    [self setButtonFrame:target];
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *ctx) {
        ctx.duration = animated ? MOVE_DURATION : 0;
        ctx.timingFunction = [CAMediaTimingFunction functionWithName:kCAMediaTimingFunctionEaseOut];
        [self->_panel.animator setFrame:target display:YES];
    } completionHandler:nil];
    if (!animated) [_panel setFrame:target display:YES];
}

// 按记下的边和比例摆到可停区域里。allowAnimation 时（键盘弹出/收起）平移过去；屏幕可见区变了（换屏幕、转屏，
// 黑场下完成）、正在转屏、关了动画时直接放
- (void)placeAllowingAnimation:(BOOL)allowAnimation {
    NSUserDefaults *d = OSKDefaults();
    NSInteger edge = [d objectForKey:@"ButtonEdge"] ? [d integerForKey:@"ButtonEdge"] : EDGE_RIGHT;
    double t = [d objectForKey:@"ButtonAlong"] ? [d doubleForKey:@"ButtonAlong"] : 0.35;
    NSRect vf = [self visibleFrame], area = [self usableFrame];
    if (NSIsEmptyRect(area)) return;
    BOOL sameScreen = NSEqualRects(vf, _placedIn);
    _placedIn = vf;
    BOOL animated = allowAnimation && sameScreen && _panel.isVisible && !OSKRotationSettling() && animationsOn();
    [self moveTo:[self frameForEdge:edge along:t in:area] animated:animated];
}

// ---- 拖到 ✕ 上隐藏 ----
// 藏起来以后得有别的入口：只有能建菜单栏图标的桌面才提供
- (BOOL)canHide { return _menuBar && !_locked; }

- (void)showTarget {
    if (![self canHide]) return;
    if (!_targetPanel) {
        _targetPanel = OSKMakePanel();
        _targetPanel.ignoresMouseEvents = YES;
        _target = [[OSKHideTarget alloc] initWithFrame:NSMakeRect(0, 0, TARGET_SIZE, TARGET_SIZE)];
        _targetPanel.contentView = _target;
    }
    NSRect area = [self usableFrame];
    NSRect f = NSMakeRect(round(NSMidX(area) - TARGET_SIZE / 2), NSMinY(area) + 20, TARGET_SIZE, TARGET_SIZE);
    _target.hot = NO;
    _targetPanel.alphaValue = 0;
    [_targetPanel setFrame:f display:YES];
    [_targetPanel orderFrontRegardless];
    [_panel orderFrontRegardless];              // 按钮在 ✕ 上面
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
        c.duration = animationsOn() ? 0.15 : 0;
        self->_targetPanel.animator.alphaValue = 1;
    } completionHandler:nil];
}

- (void)trackTarget {
    if (!_targetPanel.isVisible) return;
    NSRect a = _panel.frame, b = _targetPanel.frame;
    _target.hot = hypot(NSMidX(a) - NSMidX(b), NSMidY(a) - NSMidY(b)) <= TARGET_REACH;
}

- (void)dropped {
    BOOL hide = _targetPanel.isVisible && _target.hot && [self canHide];
    [_targetPanel orderOut:nil];
    if (!hide) {
        [self snap];
        return;
    }
    if (!_item) [self makeStatusItem];
    if (!_item) {                               // 菜单栏图标建不出来：不能藏，否则键盘没有入口
        [self snap];
        return;
    }
    [self setButtonEnabled:NO];
    [self performSelector:@selector(hintMenuBar) withObject:nil afterDelay:0.2];
}

// 告诉用户图标在哪：菜单栏图标下面弹一句话，几秒后自己消失
- (void)hintMenuBar {
    NSStatusBarButton *b = _item.button;
    if (!b.window) return;
    NSTextField *text = [NSTextField labelWithString:OSKTr(@"The keyboard is up here now.\nHold this icon to bring the button back.",
        @"Le clavier est ici maintenant.\nAppui long sur l’icône pour retrouver le bouton.", @"键盘在这里打开。\n长按这个图标可以找回按钮。")];
    text.font = [NSFont systemFontOfSize:14];
    text.alignment = NSTextAlignmentCenter;
    [text sizeToFit];
    NSView *v = [[NSView alloc] initWithFrame:NSInsetRect(text.frame, -16, -12)];
    [text setFrameOrigin:NSMakePoint(16, 12)];
    v.frameSize = NSMakeSize(NSWidth(text.frame) + 32, NSHeight(text.frame) + 24);
    [v addSubview:text];
    NSViewController *vc = [NSViewController new];
    vc.view = v;
    NSPopover *pop = [NSPopover new];
    pop.contentViewController = vc;
    pop.behavior = NSPopoverBehaviorApplicationDefined;
    [pop showRelativeToRect:b.bounds ofView:b preferredEdge:NSRectEdgeMinY];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 4 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{ [pop close]; });
}

// ---- 摇杆滚动 ----
// 手指按在按钮上，指针也在按钮上；滚动事件自带位置（CGEventSetLocation），WindowServer 按它找窗口（21G115 实测），
// 所以发往最前面那个普通窗口的中央。被键盘盖住的部分不算
- (BOOL)startScrolling {
    NSScreen *primary = NSScreen.screens.firstObject;
    NSRect area = [self usableFrame];
    if (!primary || NSIsEmptyRect(area)) return NO;
    CGRect usable = CGRectMake(NSMinX(area), NSMaxY(primary.frame) - NSMaxY(area), NSWidth(area), NSHeight(area));
    NSArray *list = CFBridgingRelease(CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID));
    for (NSDictionary *w in list) {             // 从前到后
        CGRect r;
        if ([w[(id)kCGWindowLayer] intValue] != 0 || [w[(id)kCGWindowAlpha] doubleValue] <= 0 ||
            !CGRectMakeWithDictionaryRepresentation((__bridge CFDictionaryRef)w[(id)kCGWindowBounds], &r)) continue;
        r = CGRectIntersection(r, usable);
        if (CGRectIsNull(r) || r.size.width < 120 || r.size.height < 80) continue;
        _scrollAt = CGPointMake(CGRectGetMidX(r), CGRectGetMidY(r));
        _restX = _restY = 0;
        _scrollLast = CFAbsoluteTimeGetCurrent();
        [_scrollTimer invalidate];
        _scrollTimer = [NSTimer timerWithTimeInterval:1 / 60.0 target:self selector:@selector(scrollTick) userInfo:nil repeats:YES];
        [NSRunLoop.mainRunLoop addTimer:_scrollTimer forMode:NSRunLoopCommonModes];
        return YES;
    }
    return NO;
}

- (void)stopScrolling {
    [_scrollTimer invalidate];
    _scrollTimer = nil;
}

static double scrollRate(double d, double gain) {      // 偏移（点）→ 速度（点/秒）：中间留死区，越远加速越快
    double a = (fabs(d) - OSK_SLOP) / (SCROLL_THROW - OSK_SLOP);
    if (a <= 0) return 0;
    return copysign(pow(MIN(a, 1), 1.7) * SCROLL_MAX * gain, d);
}

- (void)scrollTick {
    if (!(NSEvent.pressedMouseButtons & 3)) {   // 松开事件丢了：不能一直滚下去
        [_button cancelPress];
        [self stopScrolling];
        return;
    }
    CFAbsoluteTime now = CFAbsoluteTimeGetCurrent();
    double dt = MIN(now - _scrollLast, 0.05), gain = [OSKDefaults() doubleForKey:@"ButtonScrollSpeed"];
    _scrollLast = now;
    gain = gain > 0 ? MIN(MAX(gain, 0.25), 3) : 1;
    NSPoint d = _button.push;
    if (fabs(d.y) >= fabs(d.x) * 0.7) d.x = 0;  // 主要是上下：不带横向抖动
    else d.y = 0;
    // 往下推 = 往下看（内容上移，滚动量为负）；往右推 = 往右看
    _restY += scrollRate(d.y, gain) * dt;
    _restX -= scrollRate(d.x, gain) * dt;
    int y = (int)_restY, x = (int)_restX;
    if (!x && !y) return;
    _restY -= y;
    _restX -= x;
    CGEventRef e = CGEventCreateScrollWheelEvent(NULL, kCGScrollEventUnitPixel, 2, y, x);
    if (!e) return;
    CGEventSetLocation(e, _scrollAt);
    CGEventPost(kCGHIDEventTap, e);
    CFRelease(e);
}

- (void)snap {
    NSRect area = [self usableFrame], f = _panel.frame;
    if (NSIsEmptyRect(area)) return;
    NSPoint c = NSMakePoint(NSMidX(f), NSMidY(f));
    CGFloat dist[4] = {c.x - NSMinX(area), NSMaxX(area) - c.x, c.y - NSMinY(area), NSMaxY(area) - c.y};
    NSInteger edge = 0;
    for (NSInteger i = 1; i < 4; i++)
        if (dist[i] < dist[edge]) edge = i;
    NSRect inner = NSInsetRect(area, BUTTON_MARGIN, BUTTON_MARGIN);
    double t = (edge == EDGE_LEFT || edge == EDGE_RIGHT)
                   ? (NSMinY(f) - NSMinY(inner)) / MAX(1, NSHeight(inner) - BUTTON_SIZE)
                   : (NSMinX(f) - NSMinX(inner)) / MAX(1, NSWidth(inner) - BUTTON_SIZE);
    t = MIN(MAX(t, 0), 1);
    [OSKDefaults() setInteger:edge forKey:@"ButtonEdge"];
    [OSKDefaults() setDouble:t forKey:@"ButtonAlong"];
    _placedIn = [self visibleFrame];
    // 拖动途中不发区域（手指一直按着），松手后按吸边的终点发
    [self moveTo:[self frameForEdge:edge along:t in:area] animated:animationsOn()];
}

// 屏幕参数变了（转屏、换分辨率）：按钮一直留着，只按新屏幕直接摆好（转屏时还在黑场下）；auto 模式等安定了再判断菜单栏
- (void)screenChanged {
    _quietUntil = CFAbsoluteTimeGetCurrent() + SCREEN_QUIET;
    if (_panel.isVisible && !_button.tracking) [self placeAllowingAnimation:NO];
    if ([self tracksMenuBar]) [self evaluateSoon];
}

- (void)raise {
    if (_panel.isVisible) [_panel orderFrontRegardless];
}
@end
