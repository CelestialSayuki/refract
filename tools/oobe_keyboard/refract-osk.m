// 屏幕键盘：J81 没有实体键盘，Language Chooser、设置助理、登录窗口要输入时用。
//   refract-osk --login  LaunchAgent（LoginWindow 会话）：登录窗口（含 Language Chooser）一直显示，输密码用
//   refract-osk          LaunchAgent（Aqua 会话）：设置助理一直显示，桌面上由菜单栏图标显示/隐藏；锁屏时抬到锁屏界面上方
//   refract-osk --grant  LaunchDaemon（root）：每次开机在系统 TCC 库给本程序授权 PostEvent/Accessibility（按本程序的
//                        签名要求）；设置完成前守着控制台用户，设置助理换到 _mbsetupuser 会话时 kickstart 那边的 agent
// 面板底部置顶、不抢焦点，点键用 CGEventPost 发给前台。
#import <Cocoa/Cocoa.h>
#include <notify.h>
#import <Carbon/Carbon.h>
#import <QuartzCore/QuartzCore.h>
#import <Security/Security.h>
#import <SystemConfiguration/SystemConfiguration.h>
#include <servers/bootstrap.h>
#include <spawn.h>
#include <sqlite3.h>
#include <sys/wait.h>
#include <unistd.h>

#define SETUP_DONE "/private/var/db/.AppleSetupDone"
#define SELF_PATH "/usr/libexec/refract-osk"
#define TCC_DB "/Library/Application Support/com.apple.TCC/TCC.db"

static int run(char *const args[]) {
    pid_t pid;
    int status;
    if (posix_spawn(&pid, args[0], NULL, NULL, args, NULL) || waitpid(pid, &status, 0) < 0) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

static int grant(void) {
    CFURLRef url = CFURLCreateFromFileSystemRepresentation(NULL, (const UInt8 *)SELF_PATH, strlen(SELF_PATH), false);
    SecStaticCodeRef code; SecRequirementRef req; CFDataRef csreq;
    if (SecStaticCodeCreateWithPath(url, 0, &code) || SecCodeCopyDesignatedRequirement(code, 0, &req) ||
        SecRequirementCopyData(req, 0, &csreq)) {
        fprintf(stderr, "refract-osk: 取签名要求失败\n");
        return 2;
    }
    for (int i = 0; i < 600 && access(TCC_DB, F_OK); i++) sleep(1);     // tccd 首次启动才建库
    sqlite3 *db;
    if (sqlite3_open(TCC_DB, &db) != SQLITE_OK) return 3;
    sqlite3_busy_timeout(db, 10000);
    sqlite3_exec(db, "begin immediate", NULL, NULL, NULL);      // 两行一个事务，占锁时间尽量短
    const char *services[] = {"kTCCServicePostEvent", "kTCCServiceAccessibility"};
    for (int i = 0; i < 2; i++) {
        sqlite3_stmt *st;
        if (sqlite3_prepare_v2(db, "insert or replace into access (service, client, client_type, auth_value, "
                               "auth_reason, auth_version, csreq, flags) values (?, ?, 1, 2, 4, 1, ?, 0)",
                               -1, &st, NULL) != SQLITE_OK) return 4;
        sqlite3_bind_text(st, 1, services[i], -1, SQLITE_STATIC);
        sqlite3_bind_text(st, 2, SELF_PATH, -1, SQLITE_STATIC);
        sqlite3_bind_blob(st, 3, CFDataGetBytePtr(csreq), (int)CFDataGetLength(csreq), SQLITE_STATIC);
        int rc = sqlite3_step(st);
        sqlite3_finalize(st);
        if (rc != SQLITE_DONE) { fprintf(stderr, "refract-osk: 写 TCC 失败 %d\n", rc); return 5; }
    }
    sqlite3_exec(db, "commit", NULL, NULL, NULL);
    sqlite3_close(db);
    // 开机时 tccd 也在动这个库：它的语句撞上我们的写锁会报 database is locked，连接坏掉（unfinalized statements），
    // 之后所有授权查询一律拒绝，键盘按键全被丢。写完重启 tccd，让它重新打开库并读到新授权
    char *restart[] = {"/bin/launchctl", "kickstart", "-k", "system/com.apple.tccd.system", NULL};
    run(restart);
    // 设置助理以 _mbsetupuser 登录 Aqua 会话时，launchd 不按 RunAtLoad 拉起第三方 agent（runs = 0），
    // 但 kickstart 可以：守着控制台用户，换人就 kickstart 一次，直到设置完成
    uid_t last = 0;
    while (access(SETUP_DONE, F_OK)) {
        uid_t uid = 0;
        CFStringRef name = SCDynamicStoreCopyConsoleUser(NULL, &uid, NULL);
        if (name) CFRelease(name);
        else uid = 0;
        if (uid && uid != last) {
            char target[64];
            snprintf(target, sizeof target, "gui/%u/com.refract.osk", uid);
            char *args[] = {"/bin/launchctl", "kickstart", target, NULL};
            if (run(args) == 0) last = uid;
        }
        sleep(2);
    }
    return 0;
}

enum { K_CHAR, K_SHIFT, K_CAPS, K_CTRL, K_OPT, K_CMD, K_GLOBE };
// n 为 NULL：字符键，标签按当前键盘布局现算；否则是功能键，画这个文字或 SF Symbol
typedef struct { const char *n; int code; float w; int kind; } Key;
#define C(k) {NULL, kVK_ANSI_##k, 1, K_CHAR}
#define LEFT_OF_1 -1                // 1 左边和左 ⇧ 右边两键：键码随布局对调，用时再定
#define RIGHT_OF_SHIFT -2
// 每行 15 个单位宽
static const Key R0[] = {{NULL, LEFT_OF_1, 1, K_CHAR}, C(1), C(2), C(3), C(4), C(5), C(6), C(7), C(8), C(9), C(0),
    C(Minus), C(Equal), {"delete.left", kVK_Delete, 2, K_CHAR}};
static const Key R1[] = {{"arrow.right.to.line", kVK_Tab, 1.5, K_CHAR}, C(Q), C(W), C(E), C(R), C(T), C(Y), C(U), C(I), C(O), C(P),
    C(LeftBracket), C(RightBracket), {NULL, kVK_ANSI_Backslash, 1.5, K_CHAR}};
static const Key R2[] = {{"capslock", 0, 1.75, K_CAPS}, C(A), C(S), C(D), C(F), C(G), C(H), C(J), C(K), C(L), C(Semicolon),
    C(Quote), {"return", kVK_Return, 2.25, K_CHAR}};
static const Key R3[] = {{"shift", 0, 1.75, K_SHIFT}, {NULL, RIGHT_OF_SHIFT, 1, K_CHAR}, C(Z), C(X), C(C), C(V), C(B),
    C(N), C(M), C(Comma), C(Period), C(Slash), {"shift", 0, 2.25, K_SHIFT}};
static const Key R4[] = {{"esc", kVK_Escape, 1.25, K_CHAR}, {"globe", 0, 1, K_GLOBE}, {"control", 0, 1.25, K_CTRL}, {"option", 0, 1.25, K_OPT},
    {"command", 0, 1.25, K_CMD}, {"", kVK_Space, 5, K_CHAR}, {"arrowtriangle.left.fill", kVK_LeftArrow, 1, K_CHAR},
    {"arrowtriangle.up.fill", kVK_UpArrow, 1, K_CHAR}, {"arrowtriangle.down.fill", kVK_DownArrow, 1, K_CHAR}, {"arrowtriangle.right.fill", kVK_RightArrow, 1, K_CHAR}};
#define N(a) (int)(sizeof(a) / sizeof(*(a)))
static const Key *ROWS[] = {R0, R1, R2, R3, R4};
static const int COUNTS[] = {N(R0), N(R1), N(R2), N(R3), N(R4)};
#define BAR 26.0                    // 顶栏（拖动、大小、收起）
#define PAD 7.0                     // 键盘四周留边
#define GAP 2.5                     // 键与键之间各留一半的缝
#define KEY_RATIO 0.84              // 键高 / 单位键宽
#define ICON_W 46.0                 // 顶栏图标的点击宽度
static const CGFloat SCALES[] = {0.58, 0.74, 1.0};     // 占屏幕宽度：小、中、大

static NSString *tr(NSString *en, NSString *fr, NSString *zh) {
    NSString *l = NSLocale.preferredLanguages.firstObject;
    return [l hasPrefix:@"fr"] ? fr : [l hasPrefix:@"zh"] ? zh : en;
}

// 当前键盘布局下某键打出的字符：与 CGEvent 用同一布局、同一键盘类型，标签和打出来的字一致（AZERTY、QWERTZ……）
static NSData *gLayout;
static void loadLayout(void) {
    TISInputSourceRef src = TISCopyCurrentKeyboardLayoutInputSource();
    CFDataRef d = src ? TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData) : NULL;
    if (!d) {
        if (src) CFRelease(src);
        src = TISCopyCurrentASCIICapableKeyboardLayoutInputSource();
        d = src ? TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData) : NULL;
    }
    if (d) gLayout = [NSData dataWithData:(__bridge NSData *)d];
    if (src) CFRelease(src);
}
static NSString *charForCode(int code, UInt32 carbonMods) {
    if (!gLayout) return @"";
    UniChar out[8];
    UniCharCount n = 0;
    UInt32 dead = 0;
    if (UCKeyTranslate(gLayout.bytes, (UInt16)code, kUCKeyActionDisplay, (carbonMods >> 8) & 0xff, LMGetKbdType(),
                       kUCKeyTranslateNoDeadKeysMask, &dead, 8, &n, out)) return @"";
    return [[NSString stringWithCharacters:out length:n]
        stringByTrimmingCharactersInSet:NSCharacterSet.controlCharacterSet];
}

// 欧洲布局（法、德、西……）把 < 放在 kVK_ANSI_Grave 上，它的位置在左 ⇧ 右边，1 左边是 kVK_ISO_Section；美式相反
static int keyCode(const Key *k) {
    if (k->code >= 0) return k->code;
    BOOL iso = [charForCode(kVK_ANSI_Grave, 0) isEqual:@"<"];
    return (k->code == LEFT_OF_1) == iso ? kVK_ISO_Section : kVK_ANSI_Grave;
}
static NSString *charFor(const Key *k, UInt32 carbonMods) { return charForCode(keyCode(k), carbonMods); }

@interface Panel : NSPanel
@end
@implementation Panel
- (BOOL)canBecomeKeyWindow { return NO; }
- (BOOL)canBecomeMainWindow { return NO; }
- (NSRect)constrainFrameRect:(NSRect)f toScreen:(NSScreen *)s { return f; }
@end

// 三种状态：展开；收成角上的小图标（登录窗口、设置助理没有菜单栏图标）；完全隐藏（桌面，由菜单栏图标叫回来）
@interface Board : NSView
@property BOOL menuBar;             // 有菜单栏图标
@property(readonly) BOOL open;
@end
@implementation Board {
    BOOL shift, caps, ctrl, opt, cmd, pillDown, pillDragged, animating;
    CGFloat dragX, dragY;
    const Key *down;
    NSRect expanded, laidOut;
    CALayer *flash;
    NSTimer *repeat;
}
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:f])) {
        self.wantsLayer = YES;
        self.layerContentsRedrawPolicy = NSViewLayerContentsRedrawOnSetNeedsDisplay;
        flash = [CALayer layer];
        flash.backgroundColor = [NSColor colorWithWhite:0.5 alpha:0.5].CGColor;
        flash.cornerRadius = 6;
        flash.opacity = 0;
        [self.layer addSublayer:flash];
        _open = YES;
        loadLayout();
    }
    return self;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (BOOL)isFlipped { return YES; }
- (void)layoutChanged { loadLayout(); [self setNeedsDisplay:YES]; }

// ---- 大小与位置 ----
- (NSInteger)scale {
    id v = [NSUserDefaults.standardUserDefaults objectForKey:@"Scale"];
    return v ? MAX(0, MIN(2, [v integerValue])) : 1;
}
- (NSRect)frameForScale {                          // 底部居中，让开 Dock
    NSScreen *s = NSScreen.mainScreen;
    CGFloat w = round(s.frame.size.width * SCALES[self.scale]), u = (w - 2 * PAD) / 15.0;
    CGFloat h = round(u * KEY_RATIO * 5 + BAR + PAD), margin = self.scale == 2 ? 0 : 8;
    return NSMakeRect(round(NSMidX(s.frame) - w / 2), s.visibleFrame.origin.y + margin, w, h);
}
- (NSRect)pillFrame {
    NSRect s = NSScreen.mainScreen.frame;
    return NSMakeRect(NSMaxX(s) - 64, s.origin.y + 12, 52, 38);
}
- (void)fit {                                      // 屏幕没变不动（保留用户拖动和收起）
    NSRect screen = NSScreen.mainScreen.frame;
    if (NSIsEmptyRect(screen) || NSEqualRects(screen, laidOut)) return;
    laidOut = screen;
    expanded = [self frameForScale];
    [self.window setFrame:_open ? expanded : [self pillFrame] display:YES];
    [self setNeedsDisplay:YES];
}
- (void)applyScale:(NSInteger)n {
    [NSUserDefaults.standardUserDefaults setInteger:n forKey:@"Scale"];
    expanded = [self frameForScale];
    if (!_open) { [self setOpen:YES animated:YES]; return; }
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {      // 淡出、换大小、淡入：不逐帧重画整块键盘
        c.duration = 0.1;
        self.window.animator.alphaValue = 0;
    } completionHandler:^{
        [self.window setFrame:self->expanded display:YES];
        [self setNeedsDisplay:YES];
        [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
            c.duration = 0.14;
            self.window.animator.alphaValue = 1;
        } completionHandler:nil];
    }];
}
- (void)setOpen:(BOOL)o animated:(BOOL)anim {
    if (o == _open) return;
    [self letGo];
    if (!o) expanded = self.window.frame;
    _open = o;
    BOOL pill = !o && !self.menuBar;
    NSRect low = NSOffsetRect(expanded, 0, -36);
    CGFloat d = anim ? 0.2 : 0;
    if (o) {
        self.window.alphaValue = 0;
        [self.window setFrame:low display:YES];
        [self setNeedsDisplay:YES];
        [self.window orderFrontRegardless];
    }
    animating = YES;
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
        c.duration = d;
        c.timingFunction = [CAMediaTimingFunction functionWithName:o ? kCAMediaTimingFunctionEaseOut
                                                                     : kCAMediaTimingFunctionEaseIn];
        self.window.animator.alphaValue = o ? 1 : 0;
        [self.window.animator setFrame:o ? self->expanded : low display:NO];
    } completionHandler:^{
        self->animating = NO;
        if (self->_open != o) return;                                    // 动画没完又切换了
        if (o) return;
        if (!pill) { [self.window orderOut:nil]; return; }
        [self.window setFrame:[self pillFrame] display:YES];
        [self setNeedsDisplay:YES];
        self.window.alphaValue = 1;
    }];
}
- (void)keepFront { if ((_open || !self.menuBar) && !animating) [self.window orderFrontRegardless]; }

// ---- 几何 ----
- (CGFloat)unit { return (self.bounds.size.width - 2 * PAD) / 15.0; }
- (CGFloat)rowHeight { return (self.bounds.size.height - BAR - PAD) / 5.0; }
- (NSRect)cellFor:(int)r index:(int)i {          // 键占的整格（含缝），点击按整格算，缝里也不落空
    CGFloat u = [self unit], x = PAD;
    for (int j = 0; j < i; j++) x += ROWS[r][j].w * u;
    return NSMakeRect(x, BAR + r * [self rowHeight], ROWS[r][i].w * u, [self rowHeight]);
}
- (NSRect)rectFor:(int)r index:(int)i { return NSInsetRect([self cellFor:r index:i], GAP, GAP); }
- (NSRect)hideRect { return NSMakeRect(self.bounds.size.width - ICON_W - 4, 0, ICON_W, BAR); }
- (NSRect)sizeRect { return NSOffsetRect([self hideRect], -ICON_W, 0); }

// ---- 标签 ----
- (UInt32)mods { return (shift ? shiftKey : 0) | (caps ? alphaLock : 0) | (opt ? optionKey : 0); }
- (BOOL)isLetter:(const Key *)k {
    if (k->n) return NO;
    NSString *c = charFor(k, 0);
    return c.length == 1 && [NSCharacterSet.letterCharacterSet characterIsMember:[c characterAtIndex:0]] &&
           [c.uppercaseString isEqual:charFor(k, shiftKey)];
}
- (BOOL)latched:(const Key *)k {
    switch (k->kind) {
    case K_SHIFT: return shift; case K_CAPS: return caps; case K_CTRL: return ctrl;
    case K_OPT: return opt; case K_CMD: return cmd; default: return NO;
    }
}
// iPadOS 键盘的配色，随系统深浅外观
- (BOOL)dark {
    return [[self.effectiveAppearance bestMatchFromAppearancesWithNames:@[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]]
        isEqual:NSAppearanceNameDarkAqua];
}
- (NSColor *)ink:(CGFloat)a { return [NSColor colorWithWhite:[self dark] ? 1 : 0 alpha:a]; }
- (void)viewDidChangeEffectiveAppearance { [self setNeedsDisplay:YES]; }
- (void)text:(NSString *)s in:(NSRect)r size:(CGFloat)size alpha:(CGFloat)w {
    NSMutableParagraphStyle *p = [NSMutableParagraphStyle new];
    p.alignment = NSTextAlignmentCenter;
    NSDictionary *a = @{NSFontAttributeName: [NSFont systemFontOfSize:size], NSParagraphStyleAttributeName: p,
                        NSForegroundColorAttributeName: [self ink:w]};
    CGFloat h = [s sizeWithAttributes:a].height;
    [s drawInRect:NSMakeRect(r.origin.x, r.origin.y + (r.size.height - h) / 2, r.size.width, h) withAttributes:a];
}
- (void)symbol:(NSString *)name in:(NSRect)r size:(CGFloat)size color:(NSColor *)color {
    NSImageSymbolConfiguration *c = [NSImageSymbolConfiguration configurationWithPointSize:size weight:NSFontWeightRegular];
    if (@available(macOS 12.0, *))
        c = [c configurationByApplyingConfiguration:[NSImageSymbolConfiguration
            configurationWithPaletteColors:@[color]]];
    NSImage *i = [[NSImage imageWithSystemSymbolName:name accessibilityDescription:nil] imageWithSymbolConfiguration:c];
    NSSize z = i.size;
    [i drawInRect:NSMakeRect(NSMidX(r) - z.width / 2, NSMidY(r) - z.height / 2, z.width, z.height) fromRect:NSZeroRect
        operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = [self dark];
    CGFloat radius = _open ? (self.scale == 2 ? 0 : 14) : 12;
    [(dark ? [NSColor colorWithWhite:0.13 alpha:0.97] : [NSColor colorWithRed:0.82 green:0.83 blue:0.86 alpha:0.98]) setFill];
    [[NSBezierPath bezierPathWithRoundedRect:self.bounds xRadius:radius yRadius:radius] fill];
    if (!_open) { [self symbol:@"keyboard" in:self.bounds size:19 color:[self ink:0.85]]; return; }
    [[self ink:0.3] setFill];                                             // 拖动条
    [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(NSMidX(self.bounds) - 22, BAR / 2 - 1, 44, 4)
                                     xRadius:2 yRadius:2] fill];
    [self symbol:@"textformat.size" in:[self sizeRect] size:13 color:[self ink:0.7]];
    [self symbol:@"keyboard.chevron.compact.down" in:[self hideRect] size:14 color:[self ink:0.7]];
    NSColor *keyFill = dark ? [NSColor colorWithWhite:0.42 alpha:1] : NSColor.whiteColor;
    NSColor *fnFill = dark ? [NSColor colorWithWhite:0.27 alpha:1] : [NSColor colorWithRed:0.67 green:0.69 blue:0.74 alpha:1];
    NSColor *shade = [NSColor colorWithWhite:0 alpha:dark ? 0.45 : 0.28];
    CGFloat big = MIN([self rowHeight] * 0.48, 26), small = MAX(big * 0.58, 9);
    for (int r = 0; r < 5; r++)
        for (int i = 0; i < COUNTS[r]; i++) {
            const Key *k = &ROWS[r][i];
            NSRect rect = [self rectFor:r index:i];
            BOOL on = [self latched:k];
            [shade setFill];                                              // 键下沿一条细影
            [[NSBezierPath bezierPathWithRoundedRect:NSOffsetRect(rect, 0, 1) xRadius:6 yRadius:6] fill];
            [(on ? NSColor.whiteColor : !k->n || k->code == kVK_Space ? keyFill : fnFill) setFill];     // 按住的修饰键变白，同 iPadOS
            [[NSBezierPath bezierPathWithRoundedRect:rect xRadius:6 yRadius:6] fill];
            if (k->n) {
                NSColor *c = on ? NSColor.blackColor : [self ink:1];
                NSString *n = [NSString stringWithUTF8String:k->n];
                if (k->code == kVK_Escape) [self text:n in:rect size:big * 0.72 alpha:1];
                else if (n.length) [self symbol:on && k->kind <= K_CAPS ? [n stringByAppendingString:@".fill"] : n in:rect
                                           size:big * (k->code >= kVK_LeftArrow ? 0.5 : 0.74) color:c];
                continue;
            }
            NSString *main = charFor(k, [self mods]), *up = charFor(k, shiftKey);
            if (shift || opt || [self isLetter:k] || !up.length || [up isEqual:main]) {
                [self text:main in:rect size:big alpha:1];
                continue;
            }
            NSRect top = rect, bottom = rect;                             // 符号键像实体键盘一样标两行：上档字符在上
            top.size.height = rect.size.height * 0.46;
            bottom.origin.y += rect.size.height * 0.36;
            bottom.size.height = rect.size.height * 0.64;
            [self text:up in:top size:small alpha:0.55];
            [self text:main in:bottom size:big * 0.86 alpha:1];
        }
}

// 切到下一个已启用的输入源（系统设置里加的键盘），布局数据只留当前这一份
- (void)nextInputSource {
    NSDictionary *q = @{(__bridge id)kTISPropertyInputSourceCategory: (__bridge id)kTISCategoryKeyboardInputSource,
                        (__bridge id)kTISPropertyInputSourceIsSelectCapable: @YES};
    NSArray *all = CFBridgingRelease(TISCreateInputSourceList((__bridge CFDictionaryRef)q, false));
    TISInputSourceRef cur = TISCopyCurrentKeyboardInputSource();
    if (cur && all.count > 1) {
        id curID = (__bridge id)TISGetInputSourceProperty(cur, kTISPropertyInputSourceID);
        NSUInteger at = [all indexOfObjectPassingTest:^BOOL(id o, NSUInteger i, BOOL *stop) {
            return [(__bridge id)TISGetInputSourceProperty((__bridge TISInputSourceRef)o, kTISPropertyInputSourceID) isEqual:curID];
        }];
        TISSelectInputSource((__bridge TISInputSourceRef)all[at == NSNotFound ? 0 : (at + 1) % all.count]);
    }
    if (cur) CFRelease(cur);
    [self layoutChanged];
}

// ---- 按键 ----
- (const Key *)hit:(NSPoint)p rect:(NSRect *)rect {
    for (int r = 0; r < 5; r++)
        for (int i = 0; i < COUNTS[r]; i++)
            if (NSPointInRect(p, [self cellFor:r index:i])) { *rect = [self rectFor:r index:i]; return &ROWS[r][i]; }
    return NULL;
}
- (void)post:(const Key *)k down:(BOOL)isDown repeat:(BOOL)again {
    CGEventFlags f = 0;
    if (shift) f |= kCGEventFlagMaskShift;
    if (caps) f |= kCGEventFlagMaskAlphaShift;
    if (ctrl) f |= kCGEventFlagMaskControl;
    if (opt) f |= kCGEventFlagMaskAlternate;
    if (cmd) f |= kCGEventFlagMaskCommand;
    // 不预先建 CGEventSource：开机早期建的源在会话建好后失效，再用时 SkyLight 清理旧源死锁在自己的锁上（风火轮）
    CGEventRef e = CGEventCreateKeyboardEvent(NULL, (CGKeyCode)keyCode(k), isDown);
    CGEventSetFlags(e, f);
    if (again) CGEventSetIntegerValueField(e, kCGKeyboardEventAutorepeat, 1);
    CGEventPost(kCGHIDEventTap, e);
    CFRelease(e);
}
- (void)flashIn:(NSRect)r {
    [CATransaction begin];
    CATransaction.disableActions = YES;
    [flash removeAllAnimations];
    flash.frame = r;
    flash.opacity = 1;
    [CATransaction commit];
}
- (void)flashOut {
    CABasicAnimation *a = [CABasicAnimation animationWithKeyPath:@"opacity"];
    a.fromValue = @1;
    a.toValue = @0;
    a.duration = 0.22;
    [CATransaction begin];
    CATransaction.disableActions = YES;
    flash.opacity = 0;
    [CATransaction commit];
    [flash addAnimation:a forKey:@"fade"];
}
- (void)letGo {
    [repeat invalidate];
    repeat = nil;
    if (!down) return;
    [self post:down down:NO repeat:NO];
    down = NULL;
    [self flashOut];
    if (shift || ctrl || opt || cmd) {             // 修饰键只管下一个键；大写锁定一直保持
        shift = ctrl = opt = cmd = NO;
        [self setNeedsDisplay:YES];
    }
}
- (void)mouseDown:(NSEvent *)e {
    NSPoint p = [self convertPoint:e.locationInWindow fromView:nil];
    if (!_open) {
        pillDown = YES;
        pillDragged = NO;
        dragX = dragY = 0;
        return;
    }
    if (p.y < BAR) {
        if (NSPointInRect(p, [self hideRect])) [self setOpen:NO animated:YES];
        else if (NSPointInRect(p, [self sizeRect])) [self applyScale:(self.scale + 1) % 3];
        else [self.window performWindowDragWithEvent:e];
        return;
    }
    NSRect r;
    const Key *k = [self hit:p rect:&r];
    if (!k) return;
    [self letGo];
    switch (k->kind) {
    case K_SHIFT: shift = !shift; break;
    case K_CAPS: caps = !caps; break;
    case K_CTRL: ctrl = !ctrl; break;
    case K_OPT: opt = !opt; break;
    case K_CMD: cmd = !cmd; break;
    case K_GLOBE: [self nextInputSource]; break;
    default:
        down = k;
        [self flashIn:r];
        [self post:k down:YES repeat:NO];
        if (cmd || ctrl) return;
        // 按住：发自动重复事件；删除、方向键连发，字母键由系统弹出重音字符选单
        repeat = [NSTimer scheduledTimerWithTimeInterval:0.06 repeats:YES block:^(NSTimer *t) {
            if (self->down) [self post:self->down down:YES repeat:YES];
        }];
        repeat.fireDate = [NSDate dateWithTimeIntervalSinceNow:0.45];
        return;
    }
    [self setNeedsDisplay:YES];
}
- (void)mouseDragged:(NSEvent *)e {
    if (_open || !pillDown) return;
    dragX += e.deltaX;
    dragY += e.deltaY;
    if (!pillDragged && hypot(dragX, dragY) < 5) return;
    pillDragged = YES;
    NSPoint origin = self.window.frame.origin;
    origin.x += e.deltaX;
    origin.y -= e.deltaY;                          // deltaY 向下为正，窗口坐标向上为正
    [self.window setFrameOrigin:origin];
}
- (void)mouseUp:(NSEvent *)e {
    if (pillDown) {
        BOOL tap = !pillDragged;
        pillDown = pillDragged = NO;
        if (tap) [self setOpen:YES animated:YES];
        return;
    }
    [self letGo];
}
@end

// 菜单栏图标：点一下显示/隐藏；右键（或按住 ⌃ 点）选大小
@interface Status : NSObject
@end
@implementation Status {
    NSStatusItem *item;
    Board *board;
}
- (instancetype)initWithBoard:(Board *)b {
    if ((self = [super init])) {
        board = b;
        item = [NSStatusBar.systemStatusBar statusItemWithLength:NSSquareStatusItemLength];
        item.autosaveName = @"refract-osk";
        NSString *name = tr(@"On-screen keyboard", @"Clavier à l’écran", @"屏幕键盘");
        item.button.image = [NSImage imageWithSystemSymbolName:@"keyboard" accessibilityDescription:name];
        item.button.toolTip = name;
        item.button.target = self;
        item.button.action = @selector(click:);
        [item.button sendActionOn:NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp];
    }
    return self;
}
- (void)click:(id)sender {
    NSEvent *e = NSApp.currentEvent;
    if (e.type != NSEventTypeRightMouseUp && !(e.modifierFlags & NSEventModifierFlagControl)) {
        [board setOpen:!board.open animated:YES];
        return;
    }
    NSMenu *m = [NSMenu new];
    NSArray *names = @[tr(@"Small", @"Petit", @"小"), tr(@"Medium", @"Moyen", @"中"), tr(@"Large", @"Grand", @"大")];
    for (int i = 0; i < 3; i++) {
        NSMenuItem *mi = [m addItemWithTitle:names[i] action:@selector(pick:) keyEquivalent:@""];
        mi.target = self;
        mi.tag = i;
        mi.state = board.scale == i ? NSControlStateValueOn : NSControlStateValueOff;
    }
    [m popUpMenuPositioningItem:nil atLocation:NSMakePoint(0, item.button.bounds.size.height + 4) inView:item.button];
}
- (void)pick:(NSMenuItem *)mi { [board applyScale:mi.tag]; }
@end

// 手动锁屏：loginwindow 锁屏/解锁时发分布式通知 com.apple.screenIsLocked / screenIsUnlocked（日志里的
// "Sending com.apple.screenIsLocked"）。会话字典里没有 CGSSessionScreenIsLocked 这个键（21G115 实测）
// 手动锁屏时 loginwindow 把锁屏窗口放在自己的无管理空间（绝对层级 kSLSSpaceAbsoluteLevelScreenLock=300），
// WindowServer 此时只显示锁屏空间及更高层空间里的窗口，光把窗口层级调高没用（实测：加窗口标签、改窗口层级都不显示）。
// 键盘窗口要放进自己建的 300 级无管理空间并显示（LoginUIKit 的 LUIUnmanagedSpaceManager 也是这么做；上机实测可见）。
extern int CGSMainConnectionID(void);
extern unsigned long long CGSSpaceCreate(int cid, int type, void *options);
extern void CGSSpaceSetAbsoluteLevel(int cid, unsigned long long space, int level);
extern void CGSAddWindowsToSpaces(int cid, CFArrayRef windows, CFArrayRef spaces);
extern void CGSShowSpaces(int cid, CFArrayRef spaces);
static unsigned long long gLockSpace;
static void raiseOverLockScreen(NSWindow *window) {
    int cid = CGSMainConnectionID();
    if (!gLockSpace) {
        gLockSpace = CGSSpaceCreate(cid, 1, NULL);
        CGSSpaceSetAbsoluteLevel(cid, gLockSpace, 300);
    }
    CFArrayRef windows = (__bridge CFArrayRef)@[@(window.windowNumber)], spaces = (__bridge CFArrayRef)@[@(gLockSpace)];
    CGSAddWindowsToSpaces(cid, windows, spaces);
    CGSShowSpaces(cid, spaces);
}

static BOOL onConsole(void) {
    CFDictionaryRef session = CGSessionCopyCurrentDictionary();
    if (session) CFRelease(session);
    return session != NULL;
}

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "--grant")) return grant();
    BOOL login = argc > 1 && !strcmp(argv[1], "--login");
    // 开机时 agent 可能比登录窗口会话建好还早：连 WindowServer 被拒（SkyLight "not permitted to connect ... before
    // login"），这个进程之后也连不上，窗口永远出不来。拿不到会话就以非零退出，由 launchd（KeepAlive）稍后重新拉起
    mach_port_t ws;
    while (bootstrap_look_up(bootstrap_port, "com.apple.windowserver.active", &ws) != KERN_SUCCESS) sleep(1);
    if (!onConsole()) { sleep(3); return 1; }
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        Panel *panel = [[Panel alloc] initWithContentRect:NSMakeRect(0, 0, 100, 100)
                                                styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
                                                  backing:NSBackingStoreBuffered defer:NO];
        panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary |
                                   NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorIgnoresCycle;
        panel.hidesOnDeactivate = NO;
        panel.floatingPanel = YES;
        // floatingPanel 会把层级改回 3，必须在它之后设；手动锁屏界面是 loginwindow 的 2000/2001 层，键盘要在它们之上
        panel.level = CGShieldingWindowLevel() + 2;
        panel.becomesKeyOnlyIfNeeded = YES;
        panel.canBecomeVisibleWithoutLogin = YES;      // 登录窗口阶段也能显示
        panel.opaque = NO;
        panel.backgroundColor = NSColor.clearColor;
        panel.hasShadow = YES;
        panel.animationBehavior = NSWindowAnimationBehaviorNone;
        Board *board = [[Board alloc] initWithFrame:NSMakeRect(0, 0, 100, 100)];
        panel.contentView = board;
        // 普通用户的桌面有菜单栏图标；登录窗口（root）和设置助理（_mbsetupuser）没有，收起时留小图标
        static Status *status;
        if (getuid() >= 500) {
            board.menuBar = YES;
            status = [[Status alloc] initWithBoard:board];
            (void)status;                              // 只为一直持有
        }
        [board fit];
        if (!board.menuBar) [panel orderFrontRegardless];
        if (board.menuBar) [board setOpen:NO animated:NO];      // 桌面上默认收起，只由菜单栏图标叫出来
        // 开机时 agent 常比 WindowServer 配好屏幕早起来（没有屏幕、面板尺寸为 0），换分辨率后点数也会变：
        // 屏幕参数变了就重新铺满底部
        [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidChangeScreenParametersNotification
                                                        object:nil queue:nil usingBlock:^(NSNotification *n) {
            [board fit];
        }];
        NSDistributedNotificationCenter *dnc = NSDistributedNotificationCenter.defaultCenter;
        [dnc addObserver:board selector:@selector(layoutChanged)
                    name:(__bridge NSString *)kTISNotifySelectedKeyboardInputSourceChanged object:nil
      suspensionBehavior:NSNotificationSuspensionBehaviorDeliverImmediately];
        __block BOOL hiddenBeforeLock = NO;
        [dnc addObserverForName:@"com.apple.screenIsLocked" object:nil queue:nil usingBlock:^(NSNotification *n) {
            [board fit];
            hiddenBeforeLock = !board.open;        // 锁屏要输密码：先叫出来，解锁后恢复原样
            if (board.menuBar) [board setOpen:YES animated:NO];
            [panel orderFrontRegardless];
            raiseOverLockScreen(panel);
        }];
        [dnc addObserverForName:@"com.apple.screenIsUnlocked" object:nil queue:nil usingBlock:^(NSNotification *n) {
            if (hiddenBeforeLock && board.menuBar) [board setOpen:NO animated:YES];
            notify_post("com.refract.unlocked");           // 告诉 kbtoken 看门狗：用户解锁了，Touch ID 锁定可以复位
        }];
        if (!login) notify_post("com.refract.unlocked");   // Aqua 会话刚起来 = 刚登录
        [NSTimer scheduledTimerWithTimeInterval:0.5 repeats:YES block:^(NSTimer *t) {
            if (!onConsole()) exit(1);
            // 锁屏时由通知将面板抬到锁屏空间；用户隐藏了就不再叫出来
            [board fit];
            [board keepFront];                          // 切换应用后仍保持可见
        }];
        [NSApp run];
    }
    return 0;
}
