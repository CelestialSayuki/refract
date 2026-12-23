// 屏幕键盘：J81 没有实体键盘，Language Chooser、设置助理、登录窗口、锁屏和桌面要输入时用。
//   refract-osk --login    LaunchAgent（LoginWindow 会话）：登录窗口（含 Language Chooser）先弹出贴底边的全键盘，高度限制在
//                          不挡住居中密码框的范围里；偏好 PasswordKeyboard = pad 时改为右下角的数字小键盘
//                          （点"全键盘"换成完整键盘）。收起后留一个浮动圆按钮。登录窗口以 root 运行，读
//                          /Library/Preferences/com.refract.osk.plist；锁屏时用户自己的偏好优先
//   refract-osk --desktop  LaunchAgent（Aqua 会话）：设置助理期间键盘一直先显示；设置完成后的桌面上由菜单栏图标和
//                          可拖动的浮动圆按钮开关（登录时恢复上次的开关状态，默认收起；偏好见 osk_launcher.m）；
//                          锁屏时同登录窗口，键盘抬到锁屏界面上方，解锁后回到锁屏前的样子
//   refract-osk --grant    LaunchDaemon（root）：每次开机在系统 TCC 库给本程序授权 PostEvent/Accessibility（按本程序的
//                          签名要求）；设置完成前守着控制台用户，设置助理换到 _mbsetupuser 会话时 kickstart 那边的 agent
//   --menubar              （与 --desktop、--grant 同用）把"菜单栏不自动隐藏、全屏时也显示"设成默认值，只设一次，
//                          用户或管理员之后的选择一律不动（见 seedMenuBarDefaults）
// 面板置顶、不抢焦点，点键用 CGEventPost 发给前台。键盘面板和浮动按钮的位置发给触摸插件（osk_regions.m），
// 插件在这些区域里按下即按左键，所以键能按下高亮、按住连发。
#import "osk.h"
#include <dlfcn.h>
#include <notify.h>
#include <signal.h>
#import <Carbon/Carbon.h>
#import <Security/Security.h>
#import <SystemConfiguration/SystemConfiguration.h>
#include <servers/bootstrap.h>
#include <spawn.h>
#include <sqlite3.h>
#include <sys/wait.h>
#include <unistd.h>

#define SETUP_DONE "/private/var/db/.AppleSetupDone"
#define SETTINGS_APP @"/System/Applications/Refract.app"
#define SELF_PATH "/usr/libexec/refract-osk"
#define TCC_DB "/Library/Application Support/com.apple.TCC/TCC.db"

static int run(char *const args[]) {
    pid_t pid;
    int status;
    if (posix_spawn(&pid, args[0], NULL, NULL, args, NULL) || waitpid(pid, &status, 0) < 0) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

// 键盘入口在菜单栏，所以默认让菜单栏常显：不自动隐藏（_HIHideMenuBar = NO），全屏 App 里也显示
// （AppleMenuBarVisibleInFullscreen = YES，"程序坞与菜单栏"里"在全屏幕下自动隐藏和显示菜单栏"不勾）。
// user = kCFPreferencesAnyUser（root 守护进程，写 /Library/Preferences/.GlobalPreferences.plist，对所有用户生效、
// 用户自己的设置优先）或 kCFPreferencesCurrentUser（桌面 agent，写用户自己的全局域，系统设置面板读写的就是这里）。
// 经 cfprefsd 合并写入，不覆盖文件里的其他键。这一层已有值的键不动；写用户层时，所有用户层
// （/Library/Preferences/.GlobalPreferences）已有值的键也不动（管理员的选择优先，用户层不写就沿用它）。
// 每层只种一次（com.refract.osk 里记 MenuBarDefaultsSeeded），之后用户在系统偏好设置里改、或者 defaults delete
// 删掉，都不会再被写回来。
static void seedMenuBarDefaults(CFStringRef user) {
    CFStringRef app = CFSTR("com.refract.osk"), marker = CFSTR("MenuBarDefaultsSeeded");
    CFPropertyListRef seeded = CFPreferencesCopyValue(marker, app, user, kCFPreferencesAnyHost);
    if (seeded) {
        CFRelease(seeded);
        return;
    }
    CFStringRef keys[] = {CFSTR("_HIHideMenuBar"), CFSTR("AppleMenuBarVisibleInFullscreen")};
    CFBooleanRef values[] = {kCFBooleanFalse, kCFBooleanTrue};
    for (int i = 0; i < 2; i++) {
        CFPropertyListRef old = CFPreferencesCopyValue(keys[i], kCFPreferencesAnyApplication, user,
                                                       kCFPreferencesAnyHost);
        if (!old && CFEqual(user, kCFPreferencesCurrentUser))
            old = CFPreferencesCopyValue(keys[i], kCFPreferencesAnyApplication, kCFPreferencesAnyUser,
                                         kCFPreferencesAnyHost);
        if (old) {
            CFRelease(old);
            continue;
        }
        CFPreferencesSetValue(keys[i], values[i], kCFPreferencesAnyApplication, user, kCFPreferencesAnyHost);
    }
    if (!CFPreferencesSynchronize(kCFPreferencesAnyApplication, user, kCFPreferencesAnyHost)) return;  // 下次再试
    CFPreferencesSetValue(marker, kCFBooleanTrue, app, user, kCFPreferencesAnyHost);
    CFPreferencesSynchronize(app, user, kCFPreferencesAnyHost);
}

static int grant(BOOL menubar) {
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
    if (menubar) seedMenuBarDefaults(kCFPreferencesAnyUser);   // 放在授权之后：cfprefsd 慢也不耽误按键可用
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

// ---- 通用小工具（osk.h）----

NSString *OSKTr(NSString *en, NSString *fr, NSString *zh) {
    NSString *l = NSLocale.preferredLanguages.firstObject;
    return [l hasPrefix:@"fr"] ? fr : [l hasPrefix:@"zh"] ? zh : en;
}

NSUserDefaults *OSKDefaults(void) {
    static NSUserDefaults *defaults;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        defaults = [[NSUserDefaults alloc] initWithSuiteName:@"com.refract.osk"] ?: NSUserDefaults.standardUserDefaults;
    });
    return defaults;
}

BOOL OSKPasswordPad(void) {
    NSString *v = CFBridgingRelease(CFPreferencesCopyAppValue(CFSTR("PasswordKeyboard"), CFSTR("com.refract.osk")));
    return [v isKindOfClass:NSString.class] && [v isEqualToString:@"pad"];
}

// 用事件自带的位置（CGEvent，左上角原点）而不是处理时的 NSEvent.mouseLocation：插件按下后指针马上跟着手指走，
// 等主线程处理到按下事件时光标可能已经挪开了。换成 AppKit 全局坐标（主屏左下角原点）
NSPoint OSKEventScreenLocation(NSEvent *e) {
    CGEventRef cg = e.CGEvent;
    NSScreen *primary = NSScreen.screens.firstObject;
    if (cg && primary) {
        CGPoint p = CGEventGetLocation(cg);
        return NSMakePoint(p.x, NSMaxY(primary.frame) - p.y);
    }
    return e.window ? [e.window convertPointToScreen:e.locationInWindow] : NSEvent.mouseLocation;
}

// 桌面：NSStatusWindowLevel（25），在普通窗口、浮动面板、程序坞（20）之上，菜单、弹出菜单、工具提示（101 起）之下，
// 菜单打开时能盖在键盘上面。登录窗口、设置助理、锁屏：手动锁屏界面是 loginwindow 的 2000/2001 层，键盘要在它们
// 之上，用屏蔽层 + 2（转屏遮罩 rotate_overlay.m 在 +3）
static BOOL gShielded = YES;        // main 按模式设好之前保守地用屏蔽层
NSWindowLevel OSKPanelLevel(void) {
    return gShielded ? CGShieldingWindowLevel() + 2 : NSStatusWindowLevel;
}
void OSKSetShielded(BOOL shielded) {
    gShielded = shielded;
}

@interface Panel : NSPanel
@end
@implementation Panel
- (BOOL)canBecomeKeyWindow { return NO; }
- (BOOL)canBecomeMainWindow { return NO; }
- (NSRect)constrainFrameRect:(NSRect)f toScreen:(NSScreen *)s { return f; }     // 显示/收起动画要能移到屏幕底边外
@end

NSPanel *OSKMakePanel(void) {
    Panel *panel = [[Panel alloc] initWithContentRect:NSMakeRect(0, 0, 100, 100)
                                            styleMask:NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
                                              backing:NSBackingStoreBuffered defer:NO];
    // 所有空间（含全屏空间）都在，调度中心里不动也不列出，不进 ⌘` 轮换
    panel.collectionBehavior = NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary |
                               NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorIgnoresCycle;
    panel.hidesOnDeactivate = NO;
    panel.floatingPanel = YES;
    panel.level = OSKPanelLevel();      // floatingPanel 会把层级改回 3，必须在它之后设
    panel.becomesKeyOnlyIfNeeded = YES;
    panel.canBecomeVisibleWithoutLogin = YES;      // 登录窗口阶段也能显示
    panel.opaque = NO;
    panel.backgroundColor = NSColor.clearColor;
    panel.animationBehavior = NSWindowAnimationBehaviorNone;
    panel.releasedWhenClosed = NO;
    return panel;
}

// ---- 键盘 ----

enum { K_CHAR, K_SHIFT, K_CAPS, K_CTRL, K_OPT, K_CMD, K_GLOBE, K_HIDE, K_FULL };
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

// 数字小键盘（登录窗口、锁屏输密码）：照 iPad 的密码键盘排 1 2 3 / 4 5 6 / 7 8 9 / 全键盘 0 ⌫，右列是收起和占
// 三行的换行（Mac 的密码框要按换行才提交）。用小键盘键码：数字不随布局变（AZERTY 主键盘上的数字要按上档）
typedef struct { Key k; int col, row, rows; } PadKey;
#define P(d) {NULL, kVK_ANSI_Keypad##d, 1, K_CHAR}
static const PadKey PADKEYS[] = {
    {P(1), 0, 0, 1}, {P(2), 1, 0, 1}, {P(3), 2, 0, 1}, {{"keyboard.chevron.compact.down", 0, 1, K_HIDE}, 3, 0, 1},
    {P(4), 0, 1, 1}, {P(5), 1, 1, 1}, {P(6), 2, 1, 1}, {{"return", kVK_Return, 1, K_CHAR}, 3, 1, 3},
    {P(7), 0, 2, 1}, {P(8), 1, 2, 1}, {P(9), 2, 2, 1},
    {{"keyboard", 0, 1, K_FULL}, 0, 3, 1}, {P(0), 1, 3, 1}, {{"delete.left", kVK_Delete, 1, K_CHAR}, 2, 3, 1},
};
#define PAD_PITCH 64.0              // 数字小键盘每格（含缝）64 点：面板 4 × 64 + 2 × PAD = 270 点见方
#define PASSWORD_MAX 0.31           // 输密码时全键盘顶边不超过屏幕高度的这个比例
#define PASSWORD_MARGIN 6.0
#define PAD_MARGIN 16.0             // 数字小键盘离屏幕可见区右边、底边的距离

#define REPEAT_DELAY 0.45           // 按住多久开始连发（秒）
#define REPEAT_INTERVAL 0.06        // 连发间隔（秒）
#define REPEAT_MAX 30.0             // 一次按住最多连发多久（秒）：收不到松开事件时也会停下

// 当前键盘布局下某键打出的字符：与 CGEvent 用同一布局、同一键盘类型，标签和打出来的字一致（AZERTY、QWERTZ……）。
// 只在主线程读写（加载在 init 和输入源变化的分布式通知里，通知投递到主线程）；NSData 是拷贝出来的，不引用输入源对象
static NSData *gLayout;
static BOOL gISO;                   // 欧洲布局：1 左边和左 ⇧ 右边两键的键码对调（见 keyCode）
static NSString *charForCode(int code, UInt32 carbonMods);
static void loadLayout(void) {
    TISInputSourceRef src = TISCopyCurrentKeyboardLayoutInputSource();
    CFDataRef d = src ? TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData) : NULL;
    if (!d) {
        if (src) CFRelease(src);
        src = TISCopyCurrentASCIICapableKeyboardLayoutInputSource();
        d = src ? TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData) : NULL;
    }
    gLayout = d ? [NSData dataWithData:(__bridge NSData *)d] : nil;     // 拷贝完再放掉输入源
    if (src) CFRelease(src);
    // 欧洲布局（法、德、西……）把 < 放在 kVK_ANSI_Grave 上，它的位置在左 ⇧ 右边，1 左边是 kVK_ISO_Section；美式相反。
    // 换布局时算一次，不在每次画键、发键时重算
    gISO = [charForCode(kVK_ANSI_Grave, 0) isEqual:@"<"];
}
static NSString *charForCode(int code, UInt32 carbonMods) {
    if (gLayout.length < sizeof(UCKeyboardLayout)) return @"";
    UniChar out[8];
    UniCharCount n = 0;
    UInt32 dead = 0;
    if (UCKeyTranslate(gLayout.bytes, (UInt16)code, kUCKeyActionDisplay, (carbonMods >> 8) & 0xff, LMGetKbdType(),
                       kUCKeyTranslateNoDeadKeysMask, &dead, 8, &n, out)) return @"";
    return [[NSString stringWithCharacters:out length:n]
        stringByTrimmingCharactersInSet:NSCharacterSet.controlCharacterSet];
}
static int keyCode(const Key *k) {
    if (k->code >= 0) return k->code;
    return (k->code == LEFT_OF_1) == gISO ? kVK_ISO_Section : kVK_ANSI_Grave;
}
static NSString *charFor(const Key *k, UInt32 carbonMods) { return charForCode(keyCode(k), carbonMods); }
// 删除和方向键按下就发（连发要跟手）；其他字符键松手才发，按住不动超过 REPEAT_DELAY 才转成按下
static BOOL firesOnPress(const Key *k) {
    return k->kind == K_CHAR && (k->code == kVK_Delete || (k->code >= kVK_LeftArrow && k->code <= kVK_UpArrow));
}

// 两种样子：全键盘（底部居中，三档大小，可拖动）、数字小键盘（右下角）；收起时整个面板 orderOut
@interface Board : NSView
@property(readonly) BOOL open, pad;
@property (nonatomic) BOOL passwordEntry;   // 登录窗口、锁屏：全键盘停在不挡密码框的地方，按偏好先出数字小键盘
@property (copy) void (^onChange)(void);   // 显示与否、停靠位置变了（区域、浮动按钮避让、记偏好由主程序做）
- (void)setOpen:(BOOL)o animated:(BOOL)anim;
- (void)setPad:(BOOL)p;
- (void)toggle;
- (void)fit;
- (void)raise;
- (void)releaseKeys;
- (void)reload;
- (NSInteger)scale;
- (NSRect)regionFrame;
@end
@implementation Board {
    BOOL shift, caps, ctrl, opt, cmd, animating;
    // 一次触摸：tracking 从按下到抬起（或作废）；down 是手指下高亮的键；held 表示 down 已经发了 keyDown
    BOOL tracking, held, viaRight;
    const Key *down;
    int heldCode;                   // 发 keyDown 时的键码：keyUp 必须用同一个（中途换了布局，ISO 两键的键码会对调）
    NSTimeInterval heldSince;
    NSRect expanded, laidOut;       // 桌面上全键盘停的位置（含用户拖动）；上次布局用的屏幕
    NSRect password;                // 输密码时全键盘停的位置
    NSInteger applied;              // 已套用的大小（偏好从外面改了才重新铺）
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
        loadLayout();
    }
    return self;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (BOOL)isFlipped { return YES; }
- (void)layoutChanged { loadLayout(); [self setNeedsDisplay:YES]; }
- (void)changed { if (self.onChange) self.onChange(); }

// ---- 大小与位置 ----
- (NSInteger)scale {
    id v = [OSKDefaults() objectForKey:@"Scale"];
    return v ? MAX(0, MIN(2, [v integerValue])) : 1;
}
- (NSRect)frameForScale {                          // 底部居中，让开 Dock
    NSScreen *s = NSScreen.mainScreen;
    CGFloat w = round(s.frame.size.width * SCALES[self.scale]), u = (w - 2 * PAD) / 15.0;
    CGFloat h = round(u * KEY_RATIO * 5 + BAR + PAD), margin = self.scale == 2 ? 0 : 8;
    return NSMakeRect(round(NSMidX(s.frame) - w / 2), s.visibleFrame.origin.y + margin, w, h);
}
// 输密码：贴着屏幕底边（登录窗口、锁屏没有 Dock），高度不超过屏幕的 PASSWORD_MAX，密码框在屏幕中线稍下，不会被盖住
- (NSRect)frameForPassword {
    NSRect s = NSScreen.mainScreen.frame, f = [self frameForScale];
    CGFloat limit = NSHeight(s) * PASSWORD_MAX - PASSWORD_MARGIN;
    if (NSHeight(f) > limit) {
        CGFloat w = floor((limit - BAR - PAD) / (KEY_RATIO * 5) * 15 + 2 * PAD);
        f = NSMakeRect(round(NSMidX(s) - w / 2), 0, w, floor(limit));
    }
    f.origin.y = NSMinY(s) + PASSWORD_MARGIN;
    return f;
}
// 数字小键盘停在右下角：macOS 12 的密码框水平居中、在屏幕中线稍下，1024×768 横屏时面板左边在 x ≈ 738，
// 离密码框右端还有一百多点
- (NSRect)padFrame {
    NSRect vf = NSScreen.mainScreen.visibleFrame;
    CGFloat side = 4 * PAD_PITCH + 2 * PAD;
    return NSMakeRect(NSMaxX(vf) - PAD_MARGIN - side, NSMinY(vf) + PAD_MARGIN, side, side);
}
- (NSRect)shownFrame { return _pad ? [self padFrame] : _passwordEntry ? password : expanded; }
// 发给触摸插件和浮动按钮的区域：显示中就是停靠的终点（动画途中也按终点算，手指落在正滑上来的键盘上照样按住），
// 收起时一开始就清掉
- (NSRect)regionFrame { return _open ? [self shownFrame] : NSZeroRect; }
- (void)fit {                                      // 屏幕没变不动（保留用户拖动和收起）
    NSRect screen = NSScreen.mainScreen.frame;
    if (NSIsEmptyRect(screen) || NSEqualRects(screen, laidOut)) return;
    laidOut = screen;
    expanded = [self frameForScale];
    password = [self frameForPassword];
    applied = self.scale;
    if (_open) [self.window setFrame:[self shownFrame] display:YES];
    [self setNeedsDisplay:YES];
    [self changed];
}
// 用户拖动全键盘（顶栏 performWindowDragWithEvent）：记下新位置，停下来再发区域（拖动途中手指一直按着，用不上）
- (void)windowMoved:(NSNotification *)n {
    if (!_open || _pad || animating) return;
    if (_passwordEntry) password = self.window.frame;
    else expanded = self.window.frame;
    [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(changed) object:nil];
    [self performSelector:@selector(changed) withObject:nil afterDelay:0.15];
}
// 淡出、换尺寸、淡入：不逐帧重画整块键盘
- (void)fade {
    animating = YES;
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
        c.duration = 0.1;
        self.window.animator.alphaValue = 0;
    } completionHandler:^{
        if (self->_open) [self.window setFrame:[self shownFrame] display:YES];  // 淡出期间可能又换了一次：按最新的
        [self setNeedsDisplay:YES];
        [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
            c.duration = 0.14;
            self.window.animator.alphaValue = self->_open ? 1 : 0;
        } completionHandler:^{
            self->animating = NO;
        }];
    }];
}
- (void)rescale {
    applied = self.scale;
    expanded = [self frameForScale];
    password = [self frameForPassword];
}
// 偏好从外面改了（设置 App）：大小变了就换，正显示着就淡出淡入
- (void)reload {
    if (self.scale == applied) return;
    [self cancelTouch];
    [self rescale];
    if (_open && !_pad) [self fade];
    [self changed];
}
- (void)applyScale:(NSInteger)n {
    [OSKDefaults() setInteger:n forKey:@"Scale"];
    [self rescale];
    BOOL wasPad = _pad;
    [self setPad:NO];                               // 选大小 = 要全键盘（显示中的数字小键盘会淡出淡入换过去）
    if (!_open) [self setOpen:YES animated:YES];
    else if (!wasPad) [self fade];
    [self changed];
}
- (void)pickScale:(NSMenuItem *)mi { [self applyScale:mi.tag]; }
// 全键盘 ↔ 数字小键盘
- (void)setPad:(BOOL)p {
    if (p == _pad) return;
    [self cancelTouch];
    [self consumeModifiers];
    _pad = p;
    if (_open) [self fade];
    else [self setNeedsDisplay:YES];
    [self changed];
}
- (void)setOpen:(BOOL)o animated:(BOOL)anim {
    if (o == _open) {
        if (o) [self.window orderFrontRegardless];
        return;
    }
    [self cancelTouch];
    _open = o;
    NSRect target = [self shownFrame], low = NSOffsetRect(target, 0, -36);
    CGFloat d = anim && !NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion ? 0.2 : 0;
    if (o) {
        self.window.alphaValue = 0;
        [self.window setFrame:low display:YES];
        [self setNeedsDisplay:YES];
        [self.window orderFrontRegardless];
    }
    [self changed];                                 // 先发区域：浮动按钮马上让位，插件马上认键盘
    animating = YES;
    [NSAnimationContext runAnimationGroup:^(NSAnimationContext *c) {
        c.duration = d;
        c.timingFunction = [CAMediaTimingFunction functionWithName:o ? kCAMediaTimingFunctionEaseOut
                                                                     : kCAMediaTimingFunctionEaseIn];
        self.window.animator.alphaValue = o ? 1 : 0;
        [self.window.animator setFrame:o ? target : low display:NO];
    } completionHandler:^{
        if (self->_open != o) return;               // 动画没完又切换了：由后一次收尾
        self->animating = NO;
        if (o) [self.window setFrame:[self shownFrame] display:YES];   // 动画途中换过样子（数字/全键盘）
        else [self.window orderOut:nil];
    }];
}
// 菜单栏、浮动按钮：开关键盘。输密码的场合按偏好弹出数字小键盘或全键盘
- (void)toggle {
    if (!_open && self.passwordEntry) [self setPad:OSKPasswordPad()];
    [self setOpen:!_open animated:YES];
}
// 收起键：输密码、偏好数字小键盘时，全键盘先回到数字小键盘；其余情况收起
- (void)dismiss {
    if (!_pad && self.passwordEntry && OSKPasswordPad()) [self setPad:YES];
    else [self setOpen:NO animated:YES];
}
- (void)raise { if (_open && !animating) [self.window orderFrontRegardless]; }

// ---- 几何 ----
- (CGFloat)unit { return (self.bounds.size.width - 2 * PAD) / 15.0; }
- (CGFloat)rowHeight { return _pad ? (self.bounds.size.height - 2 * PAD) / 4.0 : (self.bounds.size.height - BAR - PAD) / 5.0; }
// 每个键占的整格（含缝）：点击按整格算，缝里也不落空
- (void)eachKey:(void (^)(const Key *k, NSRect cell, BOOL *stop))f {
    BOOL stop = NO;
    CGFloat rh = [self rowHeight];
    if (_pad) {
        CGFloat u = (self.bounds.size.width - 2 * PAD) / 4.0;
        for (int i = 0; i < N(PADKEYS) && !stop; i++) {
            const PadKey *p = &PADKEYS[i];
            f(&p->k, NSMakeRect(PAD + p->col * u, PAD + p->row * rh, u, p->rows * rh), &stop);
        }
        return;
    }
    CGFloat u = [self unit];
    for (int r = 0; r < 5 && !stop; r++) {
        CGFloat x = PAD;
        for (int i = 0; i < COUNTS[r] && !stop; i++) {
            f(&ROWS[r][i], NSMakeRect(x, BAR + r * rh, ROWS[r][i].w * u, rh), &stop);
            x += ROWS[r][i].w * u;
        }
    }
}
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
    NSImageSymbolConfiguration *c = [[NSImageSymbolConfiguration configurationWithPointSize:size weight:NSFontWeightRegular]
        configurationByApplyingConfiguration:[NSImageSymbolConfiguration configurationWithPaletteColors:@[color]]];
    NSImage *i = [[NSImage imageWithSystemSymbolName:name accessibilityDescription:nil] imageWithSymbolConfiguration:c];
    NSSize z = i.size;
    [i drawInRect:NSMakeRect(NSMidX(r) - z.width / 2, NSMidY(r) - z.height / 2, z.width, z.height) fromRect:NSZeroRect
        operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
}
- (void)drawRect:(NSRect)dirty {
    BOOL dark = [self dark];
    CGFloat radius = !_pad && self.scale == 2 ? 0 : 14;
    [(dark ? [NSColor colorWithWhite:0.13 alpha:0.97] : [NSColor colorWithRed:0.82 green:0.83 blue:0.86 alpha:0.98]) setFill];
    [[NSBezierPath bezierPathWithRoundedRect:self.bounds xRadius:radius yRadius:radius] fill];
    if (!_pad) {
        [[self ink:0.3] setFill];                                         // 拖动条
        [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(NSMidX(self.bounds) - 22, BAR / 2 - 1, 44, 4)
                                         xRadius:2 yRadius:2] fill];
        [self symbol:@"textformat.size" in:[self sizeRect] size:13 color:[self ink:0.7]];
        [self symbol:@"keyboard.chevron.compact.down" in:[self hideRect] size:14 color:[self ink:0.7]];
    }
    NSColor *keyFill = dark ? [NSColor colorWithWhite:0.42 alpha:1] : NSColor.whiteColor;
    NSColor *fnFill = dark ? [NSColor colorWithWhite:0.27 alpha:1] : [NSColor colorWithRed:0.67 green:0.69 blue:0.74 alpha:1];
    NSColor *shade = [NSColor colorWithWhite:0 alpha:dark ? 0.45 : 0.28];
    CGFloat big = MIN([self rowHeight] * 0.48, 26), small = MAX(big * 0.58, 9);
    UInt32 mods = [self mods];
    [self eachKey:^(const Key *k, NSRect cell, BOOL *stop) {
        NSRect rect = NSInsetRect(cell, GAP, GAP);
        BOOL on = [self latched:k];
        [shade setFill];                                                  // 键下沿一条细影
        [[NSBezierPath bezierPathWithRoundedRect:NSOffsetRect(rect, 0, 1) xRadius:6 yRadius:6] fill];
        [(on ? NSColor.whiteColor : !k->n || k->code == kVK_Space ? keyFill : fnFill) setFill];     // 按住的修饰键变白，同 iPadOS
        [[NSBezierPath bezierPathWithRoundedRect:rect xRadius:6 yRadius:6] fill];
        if (k->n) {
            NSColor *c = on ? NSColor.blackColor : [self ink:1];
            NSString *n = [NSString stringWithUTF8String:k->n];
            if (k->code == kVK_Escape) [self text:n in:rect size:big * 0.72 alpha:1];
            else if (n.length) [self symbol:on && k->kind <= K_CAPS ? [n stringByAppendingString:@".fill"] : n in:rect
                                       size:big * (k->code >= kVK_LeftArrow ? 0.5 : 0.74) color:c];
            return;
        }
        NSString *main = charFor(k, mods), *up = charFor(k, shiftKey);
        if (self->shift || self->opt || [self isLetter:k] || !up.length || [up isEqual:main]) {
            [self text:main in:rect size:big alpha:1];
            return;
        }
        NSRect top = rect, bottom = rect;                                 // 符号键像实体键盘一样标两行：上档字符在上
        top.size.height = rect.size.height * 0.46;
        bottom.origin.y += rect.size.height * 0.36;
        bottom.size.height = rect.size.height * 0.64;
        [self text:up in:top size:small alpha:0.55];
        [self text:main in:bottom size:big * 0.86 alpha:1];
    }];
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
// 一次触摸：按下只高亮手指下的键，手指可以滑到别的键（高亮跟着走），抬起时发手指下那个键（keyDown + keyUp），
// 滑出键盘作废。按住同一个键不动超过 REPEAT_DELAY 就转成真正按下（keyDown），之后发自动重复事件，抬起发 keyUp：
// 删除、方向键连发，字母键由系统弹出重音字符选单。删除和方向键按下就发 keyDown。修饰键、🌐、收起在按下时生效。
// 按下高亮、按住连发要靠触摸插件在键盘区域里按下即按左键（osk_regions.m）；区域外的长按是右键，也当左键处理（兜底）
- (const Key *)hit:(NSPoint)p rect:(NSRect *)rect {
    __block const Key *found = NULL;
    [self eachKey:^(const Key *k, NSRect cell, BOOL *stop) {
        if (!NSPointInRect(p, cell)) return;
        found = k;
        *rect = NSInsetRect(cell, GAP, GAP);
        *stop = YES;
    }];
    return found;
}
- (void)post:(int)code down:(BOOL)isDown repeat:(BOOL)again {
    CGEventFlags f = 0;
    if (shift) f |= kCGEventFlagMaskShift;
    if (caps) f |= kCGEventFlagMaskAlphaShift;
    if (ctrl) f |= kCGEventFlagMaskControl;
    if (opt) f |= kCGEventFlagMaskAlternate;
    if (cmd) f |= kCGEventFlagMaskCommand;
    // 不预先建 CGEventSource：开机早期建的源在会话建好后失效，再用时 SkyLight 清理旧源死锁在自己的锁上（风火轮）
    CGEventRef e = CGEventCreateKeyboardEvent(NULL, (CGKeyCode)code, isDown);
    if (!e) return;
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
- (void)arm:(NSTimeInterval)after {
    [repeat invalidate];
    repeat = [NSTimer scheduledTimerWithTimeInterval:after target:self selector:@selector(tick) userInfo:nil repeats:NO];
}
- (void)disarm {
    [repeat invalidate];
    repeat = nil;
}
// 修饰键只管下一个键；大写锁定一直保持
- (void)consumeModifiers {
    if (!(shift || ctrl || opt || cmd)) return;
    shift = ctrl = opt = cmd = NO;
    [self setNeedsDisplay:YES];
}
// 转成按下：发 keyDown，next 秒后开始连发（带 ⌘、⌃ 的组合键不连发，但定时器照样跑，用来发现丢了的松开）
- (void)holdDown:(NSTimeInterval)next {
    held = YES;
    heldSince = NSProcessInfo.processInfo.systemUptime;
    heldCode = keyCode(down);
    [self post:heldCode down:YES repeat:NO];
    [self arm:next];
}
// 每次连发前确认手指还按着：松开事件可能丢（窗口被移走、事件被别的进程吃掉），不查的话按键会一直连发下去。
// 指针按键都没按着：还没转成按下的当作松手（照常发这个键，免得抬起事件还在队列里时这一下被吞掉），已经按下的
// 发 keyUp 结束；按住超过 REPEAT_MAX 也结束。结束后整次触摸作废（tracking 清掉），这次按压迟到的拖动、抬起事件
// 都直接忽略，不会按手指位置重新选键、凭空多发一次
- (void)tick {
    repeat = nil;
    if (!tracking || !down) return;
    BOOL pressed = (NSEvent.pressedMouseButtons & 3) != 0;
    if (!held) {
        if (!pressed) [self finishTouch];
        else [self holdDown:REPEAT_INTERVAL];       // 按住不动：转成按下，马上开始重复（重音选单要靠重复事件）
        return;
    }
    if (!pressed || NSProcessInfo.processInfo.systemUptime - heldSince > REPEAT_MAX) {
        [self cancelTouch];
        return;
    }
    if (!(cmd || ctrl)) [self post:heldCode down:YES repeat:YES];
    [self arm:REPEAT_INTERVAL];
}
// 抬起：已按下的发 keyUp；还没按下的发一次完整的按键
- (void)finishTouch {
    tracking = viaRight = NO;
    [self disarm];
    const Key *k = down;
    BOOL wasHeld = held;
    down = NULL;
    held = NO;
    if (!k) return;
    int code = wasHeld ? heldCode : keyCode(k);
    if (!wasHeld) [self post:code down:YES repeat:NO];
    [self post:code down:NO repeat:NO];
    [self flashOut];
    [self consumeModifiers];
}
// 作废：已经发了 keyDown 的必须配一个 keyUp，没按下的什么也不发
- (void)cancelTouch {
    [self disarm];
    if (down) {
        if (held) {
            [self post:heldCode down:NO repeat:NO];
            [self consumeModifiers];
        }
        [self flashOut];
    }
    down = NULL;
    held = tracking = viaRight = NO;
}
- (void)releaseKeys { [self cancelTouch]; }
- (void)mouseDown:(NSEvent *)e {
    NSPoint p = [self convertPoint:e.locationInWindow fromView:nil];
    [self cancelTouch];                             // 上一次触摸没收到抬起（不该发生）：先收尾
    if (!_open) return;
    if (!_pad && p.y < BAR) {
        if (NSPointInRect(p, [self hideRect])) [self dismiss];
        else if (NSPointInRect(p, [self sizeRect])) [self applyScale:(self.scale + 1) % 3];
        else if (e.type == NSEventTypeLeftMouseDown) [self.window performWindowDragWithEvent:e];
        return;
    }
    NSRect r;
    const Key *k = [self hit:p rect:&r];
    if (!k) return;
    switch (k->kind) {
    case K_SHIFT: shift = !shift; break;
    case K_CAPS: caps = !caps; break;
    case K_CTRL: ctrl = !ctrl; break;
    case K_OPT: opt = !opt; break;
    case K_CMD: cmd = !cmd; break;
    case K_GLOBE: [self nextInputSource]; break;
    case K_HIDE: [self dismiss]; return;
    case K_FULL: [self setPad:NO]; return;
    default:
        tracking = YES;
        down = k;
        [self flashIn:r];
        if (firesOnPress(k)) [self holdDown:REPEAT_DELAY];
        else [self arm:REPEAT_DELAY];
        return;
    }
    [self setNeedsDisplay:YES];
}
- (void)mouseDragged:(NSEvent *)e {
    if (!tracking) return;
    NSPoint p = [self convertPoint:e.locationInWindow fromView:nil];
    if (!NSPointInRect(p, self.bounds)) {           // 滑出键盘：这次触摸作废
        [self cancelTouch];
        return;
    }
    if (held) return;                               // 已经按下的键不跟着滑
    NSRect r;
    const Key *k = [self hit:p rect:&r];
    if (k && k->kind != K_CHAR) k = NULL;           // 滑到修饰键等上面：不高亮，抬起时什么也不发
    if (k == down) return;
    if (down) [self flashOut];
    down = k;
    if (!k) {
        [self disarm];
        return;
    }
    [self flashIn:r];
    [self arm:REPEAT_DELAY];                        // 换了键：重新计按住的时间
}
- (void)mouseUp:(NSEvent *)e {
    if (tracking && !viaRight) [self finishTouch];
}
// 右键当左键用（兜底：插件没拿到区域、或在区域外长按时出的是右键单击，按下、抬起一起到）
- (void)rightMouseDown:(NSEvent *)e {
    if (tracking) return;
    [self mouseDown:e];
    viaRight = tracking;
}
- (void)rightMouseDragged:(NSEvent *)e {
    if (viaRight) [self mouseDragged:e];
}
- (void)rightMouseUp:(NSEvent *)e {
    if (!tracking || !viaRight) return;
    viaRight = NO;
    [self finishTouch];
}
@end

// ---- 锁屏 ----
// 手动锁屏：loginwindow 锁屏/解锁时发分布式通知 com.apple.screenIsLocked / screenIsUnlocked（日志里的
// "Sending com.apple.screenIsLocked"）。会话字典的 CGSSessionScreenIsLocked 只在锁着时才有，
// 启动时看它一次：锁屏期间本程序被重新拉起时，通知早就发过了，不看的话锁屏上没有键盘可用（上机遇到过）
// 手动锁屏时 loginwindow 把锁屏窗口放在自己的无管理空间（绝对层级 kSLSSpaceAbsoluteLevelScreenLock=300），
// WindowServer 此时只显示锁屏空间及更高层空间里的窗口，光把窗口层级调高没用（实测：加窗口标签、改窗口层级都不显示）。
// 键盘窗口要放进自己建的 300 级无管理空间并显示（LoginUIKit 的 LUIUnmanagedSpaceManager 也是这么做；上机实测可见）。
extern int CGSMainConnectionID(void);
extern unsigned long long CGSSpaceCreate(int cid, int type, void *options);
extern void CGSSpaceSetAbsoluteLevel(int cid, unsigned long long space, int level);
extern void CGSAddWindowsToSpaces(int cid, CFArrayRef windows, CFArrayRef spaces);
extern void CGSShowSpaces(int cid, CFArrayRef spaces);
static unsigned long long gLockSpace;
static NSMutableArray<NSNumber *> *gLockWindows;     // 加进锁屏空间的窗口号，解锁时移出
static void raiseOverLockScreen(NSWindow *window) {
    int cid = CGSMainConnectionID();
    if (!gLockSpace) {
        gLockSpace = CGSSpaceCreate(cid, 1, NULL);
        CGSSpaceSetAbsoluteLevel(cid, gLockSpace, 300);
    }
    // ARC 下 (__bridge CFArrayRef)@[...] 存进 C 指针时，临时数组在这条语句后就可以释放；用 NSArray 局部变量持有到调用结束
    NSArray *windows = @[@(window.windowNumber)], *spaces = @[@(gLockSpace)];
    CGSAddWindowsToSpaces(cid, (__bridge CFArrayRef)windows, (__bridge CFArrayRef)spaces);
    CGSShowSpaces(cid, (__bridge CFArrayRef)spaces);
    if (!gLockWindows) gLockWindows = [NSMutableArray new];
    if (![gLockWindows containsObject:windows[0]]) [gLockWindows addObject:windows[0]];
}

// 解锁：把窗口移出锁屏空间，再藏起、销毁这个空间，窗口回到用户空间、恢复桌面层级（层级由调用方重设）。
// 不移出的话这个 300 级空间解锁后还一直显示着，键盘盖在桌面所有东西（含菜单）上面。
// 这几个函数在 21G115 上没有用过，dlsym 取（CGS 名字取不到试 SkyLight 的 SLS 名字），缺哪个跳过哪步。
// 移不出（取不到移出函数）就既不藏也不销毁：窗口还在这个空间里，藏起空间会连键盘一起藏掉，解锁后键盘就没了；
// 销毁一个还有窗口的空间行为未知。空间留着继续显示，键盘照样可见，下次锁屏接着用同一个空间
static void *cgsSymbol(const char *cgs, const char *sls) {
    void *f = dlsym(RTLD_DEFAULT, cgs);
    return f ?: dlsym(RTLD_DEFAULT, sls);
}
static void leaveLockScreen(void) {
    if (!gLockSpace) return;
    static void (*removeWindows)(int, CFArrayRef, CFArrayRef);
    static void (*hideSpaces)(int, CFArrayRef);
    static void (*destroySpace)(int, unsigned long long);
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        removeWindows = (void (*)(int, CFArrayRef, CFArrayRef))cgsSymbol("CGSRemoveWindowsFromSpaces",
                                                                          "SLSRemoveWindowsFromSpaces");
        hideSpaces = (void (*)(int, CFArrayRef))cgsSymbol("CGSHideSpaces", "SLSHideSpaces");
        destroySpace = (void (*)(int, unsigned long long))cgsSymbol("CGSSpaceDestroy", "SLSSpaceDestroy");
    });
    if (!removeWindows) return;                     // 窗口还在空间里：不藏不毁（见上）
    int cid = CGSMainConnectionID();
    NSArray *windows = [gLockWindows copy] ?: @[], *spaces = @[@(gLockSpace)];
    if (windows.count) removeWindows(cid, (__bridge CFArrayRef)windows, (__bridge CFArrayRef)spaces);
    [gLockWindows removeAllObjects];
    // 窗口都移出了，空间是空的，才可以藏起、销毁
    if (hideSpaces) hideSpaces(cid, (__bridge CFArrayRef)spaces);
    if (destroySpace) {
        destroySpace(cid, gLockSpace);
        gLockSpace = 0;
    }
}

static BOOL onConsole(void) {
    CFDictionaryRef session = CGSessionCopyCurrentDictionary();
    if (session) CFRelease(session);
    return session != NULL;
}

static BOOL lockedAtLaunch(void) {
    NSDictionary *session = CFBridgingRelease(CGSessionCopyCurrentDictionary());
    return [session[@"CGSSessionScreenIsLocked"] boolValue];
}

// ---- 主控：显示状态、锁屏、启动按钮 ----
@interface Controller : NSObject
@end
@implementation Controller {
    BOOL _kiosk, _login, _locked, _shownBeforeLock, _lastOpen;
    NSPanel *_panel;
    Board *_board;
    OSKLauncher *_launcher;
}
// kiosk：登录窗口、设置助理，键盘默认显示、用屏蔽层；menuBar：有菜单栏按钮
- (instancetype)initKiosk:(BOOL)kiosk login:(BOOL)login menuBar:(BOOL)menuBar {
    if ((self = [super init])) {
        _kiosk = kiosk;
        _login = login;
        _panel = OSKMakePanel();
        _panel.hasShadow = YES;
        _board = [[Board alloc] initWithFrame:NSMakeRect(0, 0, 100, 100)];
        _panel.contentView = _board;
        _board.passwordEntry = login;
        if (login && OSKPasswordPad()) [_board setPad:YES];
        __weak Controller *weakSelf = self;
        __weak Board *weakBoard = _board;
        _launcher = [[OSKLauncher alloc] initWithMenuBar:menuBar action:^{ [weakBoard toggle]; }
                                                    menu:^NSMenu *{ return [weakSelf scaleMenu]; }];
        _launcher.onShowWhileLocked = ^(NSWindow *window) { raiseOverLockScreen(window); };
        _board.onChange = ^{ [weakSelf boardChanged]; };
        [NSNotificationCenter.defaultCenter addObserver:_board selector:@selector(windowMoved:)
                                                   name:NSWindowDidMoveNotification object:_panel];
        [_board fit];
        // 登录窗口、设置助理：一直先显示。桌面：照上次注销或关机时的样子（偏好 KeyboardVisible，默认收起）
        if (kiosk || [OSKDefaults() boolForKey:@"KeyboardVisible"]) [_board setOpen:YES animated:NO];
        else [self boardChanged];
    }
    return self;
}
- (NSMenu *)scaleMenu {
    NSMenu *m = [NSMenu new];
    NSArray *names = @[OSKTr(@"Small", @"Petit", @"小"), OSKTr(@"Medium", @"Moyen", @"中"), OSKTr(@"Large", @"Grand", @"大")];
    for (int i = 0; i < 3; i++) {
        NSMenuItem *mi = [m addItemWithTitle:names[i] action:@selector(pickScale:) keyEquivalent:@""];
        mi.target = _board;
        mi.tag = i;
        mi.state = !_board.pad && _board.scale == i ? NSControlStateValueOn : NSControlStateValueOff;
    }
    [m addItem:NSMenuItem.separatorItem];
    NSMenuItem *button = [m addItemWithTitle:OSKTr(@"Floating Button", @"Bouton flottant", @"浮动按钮")
                                      action:@selector(toggleButton:) keyEquivalent:@""];
    button.target = self;
    button.state = _launcher.buttonEnabled ? NSControlStateValueOn : NSControlStateValueOff;
    if ([NSFileManager.defaultManager fileExistsAtPath:SETTINGS_APP]) {
        NSMenuItem *mi = [m addItemWithTitle:OSKTr(@"Keyboard Settings…", @"Réglages du clavier…", @"键盘设置…")
                                      action:@selector(openSettings:) keyEquivalent:@""];
        mi.target = self;
    }
    return m;
}
- (void)toggleButton:(id)sender { _launcher.buttonEnabled = !_launcher.buttonEnabled; }
- (void)openSettings:(id)sender {
    NSWorkspaceOpenConfiguration *c = [NSWorkspaceOpenConfiguration configuration];
    c.arguments = @[@"--keyboard"];
    // 已经开着时参数不会再传过去：另发一条通知让它换页
    [NSDistributedNotificationCenter.defaultCenter postNotificationName:@"com.refract.settings.page" object:@"keyboard"
                                                               userInfo:nil deliverImmediately:YES];
    [NSWorkspace.sharedWorkspace openApplicationAtURL:[NSURL fileURLWithPath:SETTINGS_APP] configuration:c completionHandler:nil];
}
- (void)toggle { [_board toggle]; }
- (void)reload {
    [OSKDefaults() synchronize];
    CFPreferencesAppSynchronize(CFSTR("com.refract.osk"));
    [_board reload];
    [_launcher reload];
}
- (void)boardChanged {
    NSRect frame = [_board regionFrame];
    OSKSetRegion(OSKRegionKeyboard, frame);
    _launcher.keyboardFrame = frame;                // 浮动按钮让开键盘（收起时回到原位）
    _launcher.keyboardShown = _board.open;
    if (_board.open == _lastOpen) return;
    _lastOpen = _board.open;
    // 记下桌面上用户自己选的状态；锁屏时的强制显示和登录窗口、设置助理阶段不算
    if (!_kiosk && !_locked) [OSKDefaults() setBool:_board.open forKey:@"KeyboardVisible"];
    if (_locked && _board.open) raiseOverLockScreen(_panel);
}
- (void)fit {
    [_board fit];
    [_launcher screenChanged];
}
- (void)raise {
    [_board raise];
    [_launcher raise];
}
- (void)applyLevel {
    _panel.level = OSKPanelLevel();
    [_launcher applyLevel];
}
// 锁屏：换到屏蔽层，弹出输密码的键盘（见 PasswordKeyboard）并抬到锁屏空间
- (void)screenLocked {
    BOOL again = _locked;           // 重复的锁屏通知：不动用户在锁屏上收起或换过的键盘
    if (!_locked) _shownBeforeLock = _board.open;
    _locked = YES;
    OSKSetShielded(YES);
    [self applyLevel];
    _launcher.locked = YES;
    [self fit];
    if (again) return;
    // 桌面上的全键盘先收掉（窗口还在用户空间），换成输密码的样子后重新显示：boardChanged 会把它抬到锁屏空间
    [_board setOpen:NO animated:NO];
    _board.passwordEntry = YES;
    [_board setPad:OSKPasswordPad()];
    [_board setOpen:YES animated:YES];
}
// 解锁：窗口移出锁屏空间、回到桌面层级，键盘恢复锁屏前的显示状态（锁屏时用户收起或弹出过都不算）
- (void)screenUnlocked {
    notify_post("com.refract.unlocked");           // 告诉 kbtoken 看门狗：用户解锁了，Touch ID 锁定可以复位
    if (!_locked) return;
    _locked = NO;
    leaveLockScreen();
    OSKSetShielded(_kiosk);
    [self applyLevel];
    _launcher.locked = NO;
    // 数字小键盘不留到桌面（登录窗口会话除外，那里一直是输密码的场合）：先收起再换回全键盘，免得闪一下；
    // 再恢复锁屏前的显示状态（设置助理期间保持当前的显示与否）
    BOOL show = _kiosk ? _board.open : _shownBeforeLock;
    if (!_login) {
        [_board setOpen:NO animated:NO];
        [_board setPad:NO];
        _board.passwordEntry = NO;
    }
    [_board setOpen:show animated:NO];
    [self raise];
    OSKRegionsRefresh(YES);
}
// 退出（SIGTERM、exit）：按着的键补发 keyUp，清掉发给触摸插件的区域
- (void)shutdown {
    [_board releaseKeys];
    OSKRegionsClear();
}
- (void)layoutChanged:(NSNotification *)n { [_board layoutChanged]; }
@end

static __weak Controller *gController;
static void shutdownAtExit(void) {
    [gController shutdown];
}

int main(int argc, char **argv) {
    BOOL login = NO, grantMode = NO, menubar = NO;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--grant")) grantMode = YES;
        else if (!strcmp(argv[i], "--login")) login = YES;
        else if (!strcmp(argv[i], "--menubar")) menubar = YES;
    }
    if (grantMode) return grant(menubar);
    // 开机时 agent 可能比登录窗口会话建好还早：连 WindowServer 被拒（SkyLight "not permitted to connect ... before
    // login"），这个进程之后也连不上，窗口永远出不来。拿不到会话就以非零退出，由 launchd（KeepAlive）稍后重新拉起
    mach_port_t ws;
    while (bootstrap_look_up(bootstrap_port, "com.apple.windowserver.active", &ws) != KERN_SUCCESS) sleep(1);
    if (!onConsole()) { sleep(3); return 1; }
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
        // 普通用户的桌面有菜单栏按钮；登录窗口（root）和设置助理（_mbsetupuser）没有。登录窗口和设置助理期间键盘常驻
        BOOL menuBar = !login && getuid() >= 500;
        BOOL kiosk = !menuBar || access(SETUP_DONE, F_OK) != 0;
        if (menuBar && menubar) seedMenuBarDefaults(kCFPreferencesCurrentUser);
        OSKSetShielded(kiosk);          // 桌面用状态栏层，登录窗口、设置助理用屏蔽层（见 OSKPanelLevel）
        OSKRegionsStart();
        Controller *ctl = [[Controller alloc] initKiosk:kiosk login:login menuBar:menuBar];
        OSKRegionsRefresh(YES);         // 上一个实例被杀（SIGKILL）留下的区域：键盘没显示时也要清成 0
        // 退出时补发 keyUp、清区域：exit() 走 atexit；launchd 停止任务发 SIGTERM，在主线程收尾后按默认动作退出
        // （仍是被信号结束，launchd 的 KeepAlive 判断不变）
        gController = ctl;
        atexit(shutdownAtExit);
        signal(SIGTERM, SIG_IGN);
        static dispatch_source_t term;
        term = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
        dispatch_source_set_event_handler(term, ^{
            [ctl shutdown];
            signal(SIGTERM, SIG_DFL);
            raise(SIGTERM);
        });
        dispatch_resume(term);
        // 开机时 agent 常比 WindowServer 配好屏幕早起来（没有屏幕、面板尺寸为 0），换分辨率、转屏后点数也会变：
        // 屏幕参数变了就重新铺
        [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidChangeScreenParametersNotification
                                                        object:nil queue:nil usingBlock:^(NSNotification *n) {
            [ctl fit];
            OSKRegionsRefresh(NO);      // 屏幕宽高跟上转屏后，fit 没变位置（180°）的区域也要重新判断
        }];
        // 设置 App（或命令行）改了偏好、要开关键盘
        int token;
        notify_register_dispatch("com.refract.osk.config", &token, dispatch_get_main_queue(), ^(int t) { [ctl reload]; });
        if (!login) notify_register_dispatch("com.refract.osk.toggle", &token, dispatch_get_main_queue(), ^(int t) { [ctl toggle]; });
        NSDistributedNotificationCenter *dnc = NSDistributedNotificationCenter.defaultCenter;
        [dnc addObserver:ctl selector:@selector(layoutChanged:)
                    name:(__bridge NSString *)kTISNotifySelectedKeyboardInputSourceChanged object:nil
      suspensionBehavior:NSNotificationSuspensionBehaviorDeliverImmediately];
        [dnc addObserverForName:@"com.apple.screenIsLocked" object:nil queue:nil usingBlock:^(NSNotification *n) {
            [ctl screenLocked];
        }];
        [dnc addObserverForName:@"com.apple.screenIsUnlocked" object:nil queue:nil usingBlock:^(NSNotification *n) {
            [ctl screenUnlocked];
        }];
        if (!login && lockedAtLaunch()) [ctl screenLocked];
        else if (!login) notify_post("com.refract.unlocked");   // Aqua 会话刚起来 = 刚登录
        if (kiosk) {
            // 登录窗口、设置助理会不断换自己的窗口，隔 0.5 秒把键盘（或浮动按钮）重新提到最前；会话没了就退出重来。
            // 只在这两个阶段跑，桌面上没有定时器
            __block int ticks = 0;
            NSTimer *timer = [NSTimer scheduledTimerWithTimeInterval:0.5 repeats:YES block:^(NSTimer *t) {
                if (!onConsole()) exit(1);
                [ctl fit];
                [ctl raise];
                if (++ticks % 4 == 0) OSKRegionsRefresh(YES);    // 两个会话交接时互相清掉的区域补回来
            }];
            timer.tolerance = 0.1;
        } else {
            // 切换应用、切空间后仍保持在最前
            NSNotificationCenter *wc = NSWorkspace.sharedWorkspace.notificationCenter;
            for (NSNotificationName name in @[NSWorkspaceDidActivateApplicationNotification,
                                              NSWorkspaceActiveSpaceDidChangeNotification])
                [wc addObserverForName:name object:nil queue:nil usingBlock:^(NSNotification *n) { [ctl raise]; }];
            // 刚登录时登录窗口的键盘可能晚于我们退出、清掉同样位置的区域：启动后核对两次
            for (int64_t delay = 1; delay <= 3; delay += 2)
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, delay * (int64_t)NSEC_PER_SEC), dispatch_get_main_queue(),
                               ^{ OSKRegionsRefresh(YES); });
        }
        [NSApp run];
    }
    return 0;
}
