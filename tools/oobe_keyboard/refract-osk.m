// 屏幕键盘：J81 没有实体键盘，Language Chooser、设置助理、登录窗口要输入时用。
//   refract-osk --login  LaunchAgent（LoginWindow 会话）：登录窗口（含 Language Chooser）一直显示，输密码用
//   refract-osk          LaunchAgent（Aqua 会话）：设置助理和登录后的桌面上一直显示；锁屏时抬到锁屏界面上方
//   refract-osk --grant  LaunchDaemon（root）：每次开机在系统 TCC 库给本程序授权 PostEvent/Accessibility（按本程序的
//                        签名要求）；设置完成前守着控制台用户，设置助理换到 _mbsetupuser 会话时 kickstart 那边的 agent
// 面板底部置顶、不抢焦点，点键用 CGEventPost 发给前台。
#import <Cocoa/Cocoa.h>
#include <notify.h>
#import <Carbon/Carbon.h>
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

enum { K_CHAR, K_SHIFT, K_CAPS, K_CTRL, K_OPT, K_CMD };
typedef struct { const char *n, *s; int code; float w; int kind; } Key;
#define C(n, s, k) {n, s, kVK_ANSI_##k, 1, K_CHAR}
// 每行 15 个单位宽，左右对称（两个 ⇧ 一样宽，底行修饰键按 ⌘ 居中对称排）
static const Key R0[] = {C("`", "~", Grave), C("1", "!", 1), C("2", "@", 2), C("3", "#", 3), C("4", "$", 4),
    C("5", "%", 5), C("6", "^", 6), C("7", "&", 7), C("8", "*", 8), C("9", "(", 9), C("0", ")", 0),
    C("-", "_", Minus), C("=", "+", Equal), {"⌫", 0, kVK_Delete, 2, K_CHAR}};
static const Key R1[] = {{"⇥", 0, kVK_Tab, 1.5, K_CHAR}, C("q", 0, Q), C("w", 0, W), C("e", 0, E), C("r", 0, R),
    C("t", 0, T), C("y", 0, Y), C("u", 0, U), C("i", 0, I), C("o", 0, O), C("p", 0, P), C("[", "{", LeftBracket),
    C("]", "}", RightBracket), {"\\", "|", kVK_ANSI_Backslash, 1.5, K_CHAR}};
static const Key R2[] = {{"⇪", 0, 0, 1.75, K_CAPS}, C("a", 0, A), C("s", 0, S), C("d", 0, D), C("f", 0, F),
    C("g", 0, G), C("h", 0, H), C("j", 0, J), C("k", 0, K), C("l", 0, L), C(";", ":", Semicolon),
    C("'", "\"", Quote), {"⏎", 0, kVK_Return, 2.25, K_CHAR}};
static const Key R3[] = {{"⇧", 0, 0, 2.5, K_SHIFT}, C("z", 0, Z), C("x", 0, X), C("c", 0, C), C("v", 0, V),
    C("b", 0, B), C("n", 0, N), C("m", 0, M), C(",", "<", Comma), C(".", ">", Period), C("/", "?", Slash),
    {"⇧", 0, 0, 2.5, K_SHIFT}};
static const Key R4[] = {{"esc", 0, kVK_Escape, 1.25, K_CHAR}, {"⌃", 0, 0, 1.25, K_CTRL}, {"⌥", 0, 0, 1.25, K_OPT},
    {"⌘", 0, 0, 1.25, K_CMD}, {"", 0, kVK_Space, 6, K_CHAR}, {"←", 0, kVK_LeftArrow, 1, K_CHAR},
    {"↑", 0, kVK_UpArrow, 1, K_CHAR}, {"↓", 0, kVK_DownArrow, 1, K_CHAR}, {"→", 0, kVK_RightArrow, 1, K_CHAR}};
#define N(a) (int)(sizeof(a) / sizeof(*(a)))
static const Key *ROWS[] = {R0, R1, R2, R3, R4};
static const int COUNTS[] = {N(R0), N(R1), N(R2), N(R3), N(R4)};
#define BAR 32.0                    // 顶栏（拖动、收起）
#define PAD 6.0                     // 键盘四周留边，边上的键不贴屏幕边框
#define GAP 4.0                     // 键与键之间各留一半的缝
#define KEY_RATIO 0.85              // 键高 / 单位键宽：接近方键，手指好按

@interface Panel : NSPanel
@end
@implementation Panel
- (BOOL)canBecomeKeyWindow { return NO; }
- (BOOL)canBecomeMainWindow { return NO; }
@end

@interface Board : NSView
@end
@implementation Board {
    BOOL shift, caps, ctrl, opt, cmd, collapsed;
    BOOL collapsedPointerDown, collapsedDidDrag;
    CGFloat collapsedDragX, collapsedDragY;
    const Key *down;
    NSRect expanded, laidOut;
}
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:f])) {
        expanded = f;
    }
    return self;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (void)fit {                                      // 屏幕底部整宽；屏幕没变不动（保留用户拖动和收起）
    NSRect screen = NSScreen.mainScreen.frame;
    if (NSIsEmptyRect(screen) || NSEqualRects(screen, laidOut)) return;
    laidOut = screen;
    CGFloat unit = (screen.size.width - 2 * PAD) / 15.0;
    CGFloat height = MIN(screen.size.height * 0.42, unit * KEY_RATIO * 5 + BAR + PAD);
    expanded = NSMakeRect(screen.origin.x, screen.origin.y, screen.size.width, height);
    [self setCollapsed:collapsed];
}
- (BOOL)isFlipped { return YES; }
- (CGFloat)unit { return (self.bounds.size.width - 2 * PAD) / 15.0; }
- (CGFloat)rowHeight { return (self.bounds.size.height - BAR - PAD) / 5.0; }
- (NSRect)cellFor:(int)r index:(int)i {          // 键占的整格（含缝），点击按整格算，缝里也不落空
    CGFloat u = [self unit], x = PAD;
    for (int j = 0; j < i; j++) x += ROWS[r][j].w * u;
    return NSMakeRect(x, BAR + r * [self rowHeight], ROWS[r][i].w * u, [self rowHeight]);
}
- (NSRect)rectFor:(int)r index:(int)i { return NSInsetRect([self cellFor:r index:i], GAP, GAP); }
- (BOOL)isLetter:(const Key *)k { return k->n[0] >= 'a' && k->n[0] <= 'z' && !k->n[1]; }
- (BOOL)isSymbol:(const Key *)k { return k->kind == K_CHAR && k->s; }   // 带上档的符号键（和字母同为浅色）
- (BOOL)latched:(const Key *)k {
    switch (k->kind) {
    case K_SHIFT: return shift; case K_CAPS: return caps; case K_CTRL: return ctrl;
    case K_OPT: return opt; case K_CMD: return cmd; default: return k == down;
    }
}
- (NSString *)label:(const Key *)k {
    BOOL up = [self isLetter:k] ? (shift != caps) : shift;
    if ([self isLetter:k] && up) return [[NSString stringWithUTF8String:k->n] uppercaseString];
    return [NSString stringWithUTF8String:(up && k->s) ? k->s : k->n];
}
- (void)text:(NSString *)s in:(NSRect)r size:(CGFloat)size {
    NSMutableParagraphStyle *p = [NSMutableParagraphStyle new];
    p.alignment = NSTextAlignmentCenter;
    NSDictionary *a = @{NSFontAttributeName: [NSFont systemFontOfSize:size], NSParagraphStyleAttributeName: p,
                        NSForegroundColorAttributeName: NSColor.whiteColor};
    CGFloat h = [s sizeWithAttributes:a].height;
    [s drawInRect:NSMakeRect(r.origin.x, r.origin.y + (r.size.height - h) / 2, r.size.width, h) withAttributes:a];
}
- (NSRect)hideRect { return NSMakeRect(self.bounds.size.width - 130 - PAD, 3, 130, BAR - 6); }
- (void)drawRect:(NSRect)dirty {
    [[NSColor colorWithWhite:0.12 alpha:0.96] setFill];
    NSRectFill(self.bounds);
    if (collapsed) { [self text:@"⌨ 键盘" in:self.bounds size:22]; return; }
    [self text:@"拖动这里移动 · Refract 屏幕键盘" in:NSMakeRect(0, 0, self.bounds.size.width - 140, BAR) size:14];
    [[NSColor colorWithWhite:0.3 alpha:1] setFill];
    [[NSBezierPath bezierPathWithRoundedRect:[self hideRect] xRadius:6 yRadius:6] fill];
    [self text:@"收起 ▾" in:[self hideRect] size:15];
    for (int r = 0; r < 5; r++)
        for (int i = 0; i < COUNTS[r]; i++) {
            const Key *k = &ROWS[r][i];
            NSRect rect = [self rectFor:r index:i];
            BOOL plain = [self isLetter:k] || [self isSymbol:k] || k->code == kVK_Space;
            NSColor *fill = [self latched:k] ? [NSColor colorWithRed:0.2 green:0.45 blue:0.9 alpha:1]
                          : [NSColor colorWithWhite:plain ? 0.36 : 0.22 alpha:1];      // 功能键深一档
            [fill setFill];
            [[NSBezierPath bezierPathWithRoundedRect:rect xRadius:7 yRadius:7] fill];
            CGFloat size = MIN([self rowHeight] * (plain ? 0.42 : 0.34), 30);
            [self text:[self label:k] in:rect size:size];
        }
}
- (const Key *)hit:(NSPoint)p {
    for (int r = 0; r < 5; r++)
        for (int i = 0; i < COUNTS[r]; i++)
            if (NSPointInRect(p, [self cellFor:r index:i])) return &ROWS[r][i];
    return NULL;
}
- (void)post:(const Key *)k down:(BOOL)isDown {
    CGEventFlags f = 0;
    if (shift || (caps && [self isLetter:k])) f |= kCGEventFlagMaskShift;
    if (ctrl) f |= kCGEventFlagMaskControl;
    if (opt) f |= kCGEventFlagMaskAlternate;
    if (cmd) f |= kCGEventFlagMaskCommand;
    // 不预先建 CGEventSource：开机早期建的源在会话建好后失效，再用时 SkyLight 清理旧源死锁在自己的锁上（风火轮）
    CGEventRef e = CGEventCreateKeyboardEvent(NULL, (CGKeyCode)k->code, isDown);
    CGEventSetFlags(e, f);
    CGEventPost(kCGHIDEventTap, e);
    CFRelease(e);
}
- (void)setCollapsed:(BOOL)c {
    collapsed = c;
    NSRect f = c ? NSMakeRect(NSMaxX(expanded) - 180, expanded.origin.y + 8, 172, 56) : expanded;
    [self.window setFrame:f display:YES];
    [self setNeedsDisplay:YES];
}
- (void)mouseDown:(NSEvent *)e {
    NSPoint p = [self convertPoint:e.locationInWindow fromView:nil];
    if (collapsed) {
        collapsedPointerDown = YES;
        collapsedDidDrag = NO;
        collapsedDragX = collapsedDragY = 0;
        return;
    }
    if (p.y < BAR) {
        if (NSPointInRect(p, [self hideRect])) {
            expanded = self.window.frame;
            [self setCollapsed:YES];
        } else {
            [self.window performWindowDragWithEvent:e];
            expanded = self.window.frame;
        }
        return;
    }
    const Key *k = [self hit:p];
    if (!k) return;
    switch (k->kind) {
    case K_SHIFT: shift = !shift; break;
    case K_CAPS: caps = !caps; break;
    case K_CTRL: ctrl = !ctrl; break;
    case K_OPT: opt = !opt; break;
    case K_CMD: cmd = !cmd; break;
    default: down = k; [self post:k down:YES];
    }
    [self setNeedsDisplay:YES];
}
- (void)mouseDragged:(NSEvent *)e {
    if (!collapsed || !collapsedPointerDown) return;
    collapsedDragX += e.deltaX;
    collapsedDragY += e.deltaY;
    if (!collapsedDidDrag && hypot(collapsedDragX, collapsedDragY) < 5) return;
    collapsedDidDrag = YES;
    NSPoint origin = self.window.frame.origin;
    origin.x += e.deltaX;
    origin.y += e.deltaY;
    [self.window setFrameOrigin:origin];
}
- (void)mouseUp:(NSEvent *)e {
    if (collapsedPointerDown) {
        BOOL shouldExpand = !collapsedDidDrag;
        collapsedPointerDown = collapsedDidDrag = NO;
        if (shouldExpand) [self setCollapsed:NO];
        return;
    }
    if (!down) return;
    [self post:down down:NO];
    down = NULL;
    shift = ctrl = opt = cmd = NO;                 // 修饰键只管下一个键；大写锁定一直保持
    [self setNeedsDisplay:YES];
}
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
        Board *board = [[Board alloc] initWithFrame:NSMakeRect(0, 0, 100, 100)];
        panel.contentView = board;
        [board fit];
        [panel orderFrontRegardless];
        // 开机时 agent 常比 WindowServer 配好屏幕早起来（没有屏幕、面板尺寸为 0），换分辨率后点数也会变：
        // 屏幕参数变了就重新铺满底部
        [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidChangeScreenParametersNotification
                                                        object:nil queue:nil usingBlock:^(NSNotification *n) {
            [board fit];
        }];
        NSDistributedNotificationCenter *dnc = NSDistributedNotificationCenter.defaultCenter;
        [dnc addObserverForName:@"com.apple.screenIsLocked" object:nil queue:nil usingBlock:^(NSNotification *n) {
            [board fit];
            [panel orderFrontRegardless];
            raiseOverLockScreen(panel);
        }];
        [dnc addObserverForName:@"com.apple.screenIsUnlocked" object:nil queue:nil usingBlock:^(NSNotification *n) {
            notify_post("com.refract.unlocked");           // 告诉 kbtoken 看门狗：用户解锁了，Touch ID 锁定可以复位
        }];
        if (!login) notify_post("com.refract.unlocked");   // Aqua 会话刚起来 = 刚登录
        [NSTimer scheduledTimerWithTimeInterval:0.5 repeats:YES block:^(NSTimer *t) {
            if (!onConsole()) exit(1);
            // 登录窗口、设置助理和正常 Aqua 桌面都常驻显示；锁屏时由通知将面板抬到锁屏空间
            [board fit];
            [panel orderFrontRegardless];               // 切换应用后仍保持可见
        }];
        [NSApp run];
    }
    return 0;
}
