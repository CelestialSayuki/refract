// 屏幕键盘：J81 没有实体键盘，Language Chooser、设置助理、登录窗口、锁屏和桌面要输入时用。
//   refract-osk --login    LaunchAgent（LoginWindow 会话）：登录界面显示出来后，贴底边淡入全键盘，高度限制在不挡住居中
//                          密码框的范围里；偏好 PasswordKeyboard = pad 时改为右下角的数字小键盘（点"全键盘"换成完整
//                          键盘）。收起后留一个浮动圆按钮；首次开机的 Language Chooser 不用打字，只有浮动按钮。
//                          登录窗口以 root 运行，读 /Library/Preferences/com.refract.osk.plist；锁屏时用户自己的偏好优先
//   refract-osk --desktop  LaunchAgent（Aqua 会话）：设置助理期间平时只有浮动按钮，光标进了输入框才弹出键盘、离开就收；
//                          设置完成后的桌面上由菜单栏图标和可拖动的浮动圆按钮开关（登录时恢复上次的开关状态，默认收起；
//                          偏好见 osk_launcher.m）；锁屏时同登录窗口：等锁屏界面显示出来再淡入输密码的键盘（抬到锁屏
//                          界面上方），解锁后回到锁屏前的样子。熄屏、充电提示期间什么都不显示（见 osk_visibility.m）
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

#ifdef REFRACT_MACOS11
// 自己上色：configurationWithPaletteColors 要 macOS 12
NSImage *OSKSymbol(NSString *name, CGFloat size, NSColor *color) {
    NSImage *i = [[NSImage imageWithSystemSymbolName:name accessibilityDescription:nil]
        imageWithSymbolConfiguration:[NSImageSymbolConfiguration configurationWithPointSize:size weight:NSFontWeightRegular]];
    if (!i) return nil;
    return [NSImage imageWithSize:i.size flipped:NO drawingHandler:^BOOL(NSRect r) {
        [i drawInRect:r];
        [color set];
        NSRectFillUsingOperation(r, NSCompositingOperationSourceIn);
        return YES;
    }];
}
#endif

NSUserDefaults *OSKDefaults(void) {
    static NSUserDefaults *defaults;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        defaults = [[NSUserDefaults alloc] initWithSuiteName:@OSK_DOMAIN] ?: NSUserDefaults.standardUserDefaults;
    });
    return defaults;
}

BOOL OSKPasswordPad(void) {
    NSString *v = CFBridgingRelease(CFPreferencesCopyAppValue(CFSTR("PasswordKeyboard"), CFSTR(OSK_DOMAIN)));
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
#define BAR 30.0                    // 顶栏（拖动、大小、收起）
#define PAD 7.0                     // 键盘四周留边
#define GAP 2.5                     // 键与键之间各留一半的缝
#define KEY_RATIO 0.9               // 键高 / 单位键宽
#define ICON_W 50.0                 // 顶栏图标的点击宽度
#define MAX_HEIGHT 0.43             // 键盘最高占屏幕高度的比例：大档、宽屏时压低键高，不挡太多内容
#define PASSWORD_MAX 0.31           // 输密码时全键盘顶边不超过屏幕高度的这个比例：密码框在屏幕中线稍下，不能盖住
#define PASSWORD_MARGIN 6.0
#define SLIDE 16.0                  // 点：弹出、收起时滑动的距离
static const CGFloat SCALES[] = {0.64, 0.82, 1.0};     // 占屏幕宽度：小、中、大
static NSSize keyboardSize(NSSize screen, NSInteger scale, CGFloat maxHeight) {     // 太高时压低键高，宽度不变
    CGFloat w = round(screen.width * SCALES[scale]);
    CGFloat row = MIN((w - 2 * PAD) / 15 * KEY_RATIO, (maxHeight - BAR - PAD) / 5);
    return NSMakeSize(w, round(row * 5 + BAR + PAD));
}

// 输密码的全键盘：贴着屏幕底边（登录窗口、锁屏没有 Dock）
static NSRect passwordFrame(NSRect screen, NSInteger scale) {
    CGFloat margin = scale == 2 ? 0 : PASSWORD_MARGIN;
    NSSize z = keyboardSize(screen.size, scale, floor(screen.size.height * PASSWORD_MAX) - margin);
    return NSMakeRect(round(NSMidX(screen) - z.width / 2), NSMinY(screen) + margin, z.width, z.height);
}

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
#define PAD_PITCH 70.0              // 数字小键盘每格（含缝）70 点：面板 4 × 70 + 2 × PAD = 294 点见方
#define PAD_CLEAR 160.0             // 面板左边离屏幕中线至少这么远（居中的密码框）：竖屏放不下时格子缩小
#define PAD_MARGIN 16.0             // 数字小键盘离屏幕可见区右边、底边的距离
static CGFloat padSide(CGFloat screenWidth) {
    CGFloat fits = floor((screenWidth / 2 - PAD_CLEAR - PAD_MARGIN - 2 * PAD) / 4);
    return 4 * MAX(44, MIN(PAD_PITCH, fits)) + 2 * PAD;
}

#define REPEAT_DELAY 0.45           // 按住多久开始连发（秒）
#define REPEAT_INTERVAL 0.06        // 连发间隔（秒）
#define REPEAT_MAX 30.0             // 一次按住最多连发多久（秒）：收不到松开事件时也会停下

// 当前键盘布局下某键打出的字符：与 CGEvent 用同一布局、同一键盘类型，标签和打出来的字一致（AZERTY、QWERTZ……）。
// 只在主线程读写（加载在 init 和输入源变化的分布式通知里，通知投递到主线程）；NSData 是拷贝出来的，不引用输入源对象
static NSData *gLayout;
static NSString *gSourceName;       // 当前输入源的名字，标在空格键上：拼音和 ABC 的键面一样，只有它看得出切没切
static BOOL gISO;                   // 欧洲布局：1 左边和左 ⇧ 右边两键的键码对调（见 keyCode）
static NSString *charForCode(int code, UInt32 carbonMods);
static BOOL loadLayout(void) {      // 返回 YES：布局或名字变了，标签要重算
    TISInputSourceRef current = TISCopyCurrentKeyboardInputSource();
    NSString *name = current ? [(__bridge NSString *)TISGetInputSourceProperty(current, kTISPropertyLocalizedName) copy] : nil;
    if (current) CFRelease(current);
    TISInputSourceRef src = TISCopyCurrentKeyboardLayoutInputSource();
    CFDataRef d = src ? TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData) : NULL;
    if (!d) {
        if (src) CFRelease(src);
        src = TISCopyCurrentASCIICapableKeyboardLayoutInputSource();
        d = src ? TISGetInputSourceProperty(src, kTISPropertyUnicodeKeyLayoutData) : NULL;
    }
    NSData *layout = d ? [NSData dataWithData:(__bridge NSData *)d] : nil;      // 拷贝完再放掉输入源
    if (src) CFRelease(src);
    BOOL same = (layout == gLayout || [layout isEqual:gLayout]) && (name == gSourceName || [name isEqual:gSourceName]);
    if (same) return NO;
    gLayout = layout;
    gSourceName = name;
    // 欧洲布局（法、德、西……）把 < 放在 kVK_ANSI_Grave 上，它的位置在左 ⇧ 右边，1 左边是 kVK_ISO_Section；美式相反。
    // 换布局时算一次，不在每次画键、发键时重算
    gISO = [charForCode(kVK_ANSI_Grave, 0) isEqual:@"<"];
    return YES;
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
//
// 绘制：没有 drawRect、没有整块位图，全是 Core Animation 图层，由 WindowServer 的 GPU 合成。每个键两层：键帽（全部键
// 共用三张小图，九宫格拉伸，下沿细影画在图里）和标签（只有字那么大的位图，按内容缓存）。按下高亮是夹在两者之间的
// 唯一一层，只改位置和不透明度；修饰键、大小写只换 contents 指针，换过一次的标签不再栅格化。不用图层阴影、
// 遮罩、模糊，免得离屏渲染。
#define LABEL_CACHE_MAX 240         // 标签缓存上限（张）：一种样式常用的不到 150 张，超了就清掉重攒，不无限增长
#define BOUNCE 0.05                 // 秒：抬起后这么快又在原处按下，是触点抖动或一根手指被认成两个触点，不是第二次点按
#define BOUNCE_RADIUS 24.0          // 点：多近算原处
#define RIGHT_BOUNCE 0.3            // 秒：兜底的右键要按住长按时间才出（插件 LongPress 最小 0.3），比这早的不是新的一次点按
enum { CAP_KEY, CAP_FN, CAP_ON, CAP_COUNT };    // 键帽：字符键、功能键、按住的修饰键（白）
#define MAX_KEYS 72

@interface Board : NSView
@property(readonly) BOOL open, pad;
@property (nonatomic) BOOL passwordEntry;   // 登录窗口、锁屏：全键盘停在不挡密码框的地方，按偏好先出数字小键盘。收起时才改
@property (copy) void (^onUser)(BOOL open);  // 用户要开/关键盘：由主程序记下来，再回来调 setOpen:animated:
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
    int motion;                     // 显示/收起、换样子的动画每开始一次加一：被后一次顶掉的动画不再收尾
    // 一次触摸：tracking 从按下到抬起（或作废）；down 是手指下的键；held 表示 down 已经发了 keyDown
    BOOL tracking, held, viaRight;
    const Key *down;
    int heldCode;                   // 发 keyDown 时的键码：keyUp 必须用同一个（中途换了布局，ISO 两键的键码会对调）
    NSTimeInterval heldSince;
    NSTimeInterval liftedAt;        // 上一次抬起：事件时间戳、位置（见 bounced:）
    NSPoint liftedPoint;
    NSRect expanded, password;      // 全键盘停的位置（含用户拖动）：桌面上、输密码时，各记各的
    NSRect laidOut;                 // 上次布局用的屏幕
    NSInteger applied;              // 已套用的大小（偏好从外面改了才重新铺）
    NSTimer *repeat;
    // 现在铺着的图层。点击也按这里的格子算，换样子的淡出途中看到什么就点到什么
    int count;
    const Key *keys[MAX_KEYS];
    NSRect cells[MAX_KEYS];         // 每个键占的整格（含缝，左上角原点）：缝里也不落空
    CALayer *capLayers[MAX_KEYS], *labelLayers[MAX_KEYS];
    CALayer *stage;                 // 整块键盘（底色、键）都在里面：淡入淡出、滑动动的是它，窗口和根图层不动
    CGFloat strip;                  // 滑动期间窗口在键盘下面多出的高度，平时 0
    CALayer *flash;
    id capImages[CAP_COUNT];
    NSMutableDictionary<NSString *, id> *labels;    // 标签位图（CGImage），只存当前样式的
    BOOL builtPad, builtDark;       // 铺图层时的样式：都没变就不重铺
    NSSize builtSize;
    CGFloat builtScale;
}
- (instancetype)initWithFrame:(NSRect)f {
    if ((self = [super initWithFrame:f])) {
        self.layer = [CALayer layer];   // 自己管图层树（layer-hosting），AppKit 不给它建整块位图
        self.wantsLayer = YES;
        stage = [CALayer layer];
        stage.allowsGroupOpacity = YES;     // 半透明时整块一起淡，键不会从底色里透出来
        [self.layer addSublayer:stage];
        labels = [NSMutableDictionary new];
        liftedAt = -1;
        loadLayout();
    }
    return self;
}
- (BOOL)acceptsFirstMouse:(NSEvent *)e { return YES; }
- (BOOL)mouseDownCanMoveWindow { return NO; }
- (void)layoutChanged {
    if (loadLayout()) [self refresh:YES];       // 同一次切换会来几次通知：没变就不动
}
- (void)changed { if (self.onChange) self.onChange(); }

// ---- 大小与位置 ----
- (NSInteger)scale {
    id v = [OSKDefaults() objectForKey:@"Scale"];
    return v ? MAX(0, MIN(2, [v integerValue])) : 1;
}
- (NSRect)frameForScale {                          // 底部居中，让开 Dock
    NSScreen *s = NSScreen.mainScreen;
    NSSize z = keyboardSize(s.frame.size, self.scale, s.frame.size.height * MAX_HEIGHT);
    CGFloat margin = self.scale == 2 ? 0 : 8;
    return NSMakeRect(round(NSMidX(s.frame) - z.width / 2), s.visibleFrame.origin.y + margin, z.width, z.height);
}
- (NSRect)frameForPassword { return passwordFrame(NSScreen.mainScreen.frame, self.scale); }
- (void)rescale {
    applied = self.scale;
    expanded = [self frameForScale];
    password = [self frameForPassword];
}
// 数字小键盘停在右下角：macOS 12 的密码框水平居中、在屏幕中线稍下，1024×768 横屏时面板左边在 x = 714，
// 离密码框右端还有约 90 点
- (NSRect)padFrame {
    NSRect vf = NSScreen.mainScreen.visibleFrame;
    CGFloat side = padSide(NSScreen.mainScreen.frame.size.width);
    return NSMakeRect(NSMaxX(vf) - PAD_MARGIN - side, NSMinY(vf) + PAD_MARGIN, side, side);
}
- (NSRect)fullFrame { return _passwordEntry ? password : expanded; }
- (void)setFullFrame:(NSRect)f {
    if (_passwordEntry) password = f;
    else expanded = f;
}
- (NSRect)shownFrame { return _pad ? [self padFrame] : [self fullFrame]; }
// 发给触摸插件和浮动按钮的区域：显示中就是停靠的终点（动画途中也按终点算，手指落在正滑上来的键盘上照样按住），
// 收起时一开始就清掉
- (NSRect)regionFrame { return _open ? [self shownFrame] : NSZeroRect; }
- (void)fit {                                      // 屏幕没变不动（保留用户拖动和收起）
    NSRect screen = NSScreen.mainScreen.frame;
    if (NSIsEmptyRect(screen) || NSEqualRects(screen, laidOut)) return;
    laidOut = screen;
    [self rescale];
    if (_open) [self settle];                       // 屏幕变了：进行中的动画作废，直接到位
    [self changed];
}
// 用户拖动全键盘（顶栏 performWindowDragWithEvent）：记下新位置，停下来再发区域（拖动途中手指一直按着，用不上）
- (void)windowMoved:(NSNotification *)n {
    if (!_open || _pad || animating) return;
    [self setFullFrame:self.window.frame];
    [self settleSoon];
}
- (void)settleSoon {
    [NSObject cancelPreviousPerformRequestsWithTarget:self selector:@selector(dragSettled) object:nil];
    [self performSelector:@selector(dragSettled) withObject:nil afterDelay:0.15];
}
// 松手后整块收回屏幕里（菜单栏以下）：拖到边外的键点不到，顶栏拖出去就再也拖不回来
- (void)dragSettled {
    if (!_open || _pad || animating) return;
    if (NSEvent.pressedMouseButtons & 1) {          // 停着没松手：这时挪窗口会和手指打架
        [self settleSoon];
        return;
    }
    NSScreen *s = NSScreen.mainScreen;
    NSRect f = [self fullFrame];
    f.origin.x = MAX(NSMinX(s.frame), MIN(f.origin.x, NSMaxX(s.frame) - f.size.width));
    f.origin.y = MAX(NSMinY(s.frame), MIN(f.origin.y, NSMaxY(s.visibleFrame) - f.size.height));
    if (!NSEqualRects(f, [self fullFrame])) {
        [self setFullFrame:f];
        [self setRestFrame:f strip:0];
    }
    [self changed];
}
// 窗口去掉滑动用的多余部分 = 键盘停着时的位置
- (NSRect)restFrame {
    NSRect f = self.window.frame;
    return NSMakeRect(f.origin.x, f.origin.y + strip, f.size.width, f.size.height - strip);
}
// 窗口放到 f，下面多留 extra 给滑动用。多出来的是全透明的，点击照常落到后面的窗口
- (void)setRestFrame:(NSRect)f strip:(CGFloat)extra {
    strip = extra;
    [self.window setFrame:NSMakeRect(f.origin.x, f.origin.y - extra, f.size.width, f.size.height + extra) display:YES];
    [self placeStage];
}
// 键盘贴着窗口上边：窗口在下面变高变矮时它在屏幕上不动
- (void)placeStage {
    [CATransaction begin];
    CATransaction.disableActions = YES;
    stage.bounds = (CGRect){CGPointZero, builtSize};
    stage.position = CGPointMake(builtSize.width / 2, self.bounds.size.height - builtSize.height / 2);
    [CATransaction commit];
}
- (void)poseOpacity:(CGFloat)opacity shift:(CGFloat)y {     // 不带动画，进行中的动画作废
    [stage removeAllAnimations];
    stage.opacity = (float)opacity;
    stage.transform = CATransform3DMakeTranslation(0, y, 0);
}
// 大档铺满屏宽、没有圆角：停着时整个窗口声明为不透明，下面的内容不用混合。动画途中要透出下面，不能声明
- (void)applyOpaque {
    BOOL opaque = _open && !animating && !builtPad && stage.cornerRadius == 0;
    if (self.window.opaque != opaque) self.window.opaque = opaque;
}
// 显示着的键盘直接到位：停靠位置、完全不透明、窗口收回原大。随时可调，进行中的动画作废
- (void)settle {
    motion++;
    OSKAtomically(^{
        [self poseOpacity:1 shift:0];
        [self setRestFrame:[self shownFrame] strip:0];
        [self rebuildIfNeeded];
    });
    animating = NO;
    [self applyOpaque];
}
- (void)vanish {                                    // 收起的收尾
    motion++;
    [self.window orderOut:nil];
    OSKAtomically(^{
        [self poseOpacity:0 shift:0];
        [self setRestFrame:[self restFrame] strip:0];
    });
    animating = NO;
}
// 淡出、换尺寸、淡入：只在看不见时重铺一次图层
- (void)fade {
    int m = ++motion;
    animating = YES;
    [self applyOpaque];
    CALayer *l = stage;
    OSKMotion(0.1, ^{
        OSKLayerAnimate(l, @"opacity", OSKLayerNow(l, @"opacity"), @0, 0.1, kCAMediaTimingFunctionEaseInEaseOut);
    }, ^{
        if (m != self->motion) return;              // 又换了一次，或者收起了：由后一次收尾
        OSKAtomically(^{
            [self poseOpacity:0 shift:0];
            [self setRestFrame:[self shownFrame] strip:0];
            [self rebuildIfNeeded];
        });
        OSKMotion(0.14, ^{ OSKLayerAnimate(l, @"opacity", @0, @1, 0.14, kCAMediaTimingFunctionEaseInEaseOut); }, ^{
            if (m == self->motion) [self settle];
        });
    });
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
    if (!_open) [self user:YES];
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
    if (_open) [self fade];                         // 收起时不用管：显示时按新样子铺
    [self changed];
}
// 弹出：从停靠位置稍低处滑上来、淡入；收起反过来。途中又切换就从屏幕上现在的位置和透明度接着走，不跳也不闪。
// 系统打开"减弱动态效果"时只淡入淡出。anim 为 NO：立刻到位（熄屏时不留半截动画）
- (void)setOpen:(BOOL)o animated:(BOOL)anim {
    NSWindow *w = self.window;
    if (o == _open && (anim || !animating)) {
        if (o) [w orderFrontRegardless];
        return;
    }
    BOOL still = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion;
    BOOL changing = o != _open;
    if (changing) {
        [self cancelTouch];
        if (!o) [self consumeModifiers];            // 只管一个键的修饰键不留到下次打开
        _open = o;
    }
    int m = ++motion;                               // 先作废旧动画的收尾，再动窗口
    animating = YES;
    CGFloat slide = still || !anim ? 0 : SLIDE;
    if (o) {
        NSRect target = [self shownFrame];
        // 从头出现；收起到一半又打开、位置大小都没变时，从屏幕上现在的样子接着走
        BOOL fresh = !w.isVisible || !NSEqualRects([self restFrame], target);
        OSKAtomically(^{
            if (fresh) [self poseOpacity:0 shift:-slide];
            [self setRestFrame:target strip:fresh ? slide : MAX(slide, self->strip)];
            [self rebuildIfNeeded];
        });
        [self applyOpaque];
        [w orderFrontRegardless];
    } else {
        // 从窗口现在的样子往下走：换样子的淡出途中收起时，停靠位置的大小已经变了，按它走要重铺
        [self applyOpaque];
        OSKAtomically(^{ [self setRestFrame:[self restFrame] strip:MAX(slide, self->strip)]; });
    }
    if (changing) [self changed];                   // 先发区域：浮动按钮马上让位，插件马上认键盘
    if (m != motion) return;                        // 发区域时又切换了
    if (!anim) {
        if (o) [self settle];
        else [self vanish];
        return;
    }
    NSTimeInterval seconds = still ? 0.15 : o ? 0.28 : 0.2;
    CAMediaTimingFunctionName curve = o ? kCAMediaTimingFunctionEaseOut : kCAMediaTimingFunctionEaseIn;
    CALayer *l = stage;
    NSString *shift_ = @"transform.translation.y";
    OSKMotion(seconds, ^{
        OSKLayerAnimate(l, @"opacity", OSKLayerNow(l, @"opacity"), o ? @1 : @0, seconds, curve);
        OSKLayerAnimate(l, shift_, OSKLayerNow(l, shift_), @(o ? 0 : -slide), seconds, curve);
    }, ^{
        if (m != self->motion) return;              // 动画没完又切换了：由后一次收尾
        if (o) [self settle];
        else [self vanish];
    });
}
// 菜单栏、浮动按钮：开关键盘。输密码的场合按偏好弹出数字小键盘或全键盘
- (void)user:(BOOL)open { if (self.onUser) self.onUser(open); }
- (void)toggle {
    if (!_open && self.passwordEntry) [self setPad:OSKPasswordPad()];
    [self user:!_open];
}
// 收起键：输密码、偏好数字小键盘时，全键盘先回到数字小键盘；其余情况收起
- (void)dismiss {
    if (!_pad && self.passwordEntry && OSKPasswordPad()) [self setPad:YES];
    else [self user:NO];
}
- (void)raise { if (_open && !animating) [self.window orderFrontRegardless]; }

// ---- 几何（左上角原点；图层和窗口坐标是左下角原点，出入口处换算）----
- (NSRect)hideRect { return NSMakeRect(builtSize.width - ICON_W - 4, 0, ICON_W, BAR); }
- (NSRect)sizeRect { return NSOffsetRect([self hideRect], -ICON_W, 0); }
- (NSPoint)pointOf:(NSEvent *)e {
    NSPoint p = [self convertPoint:e.locationInWindow fromView:nil];
    CGFloat shifted = animating ? [OSKLayerNow(stage, @"transform.translation.y") doubleValue] : 0;     // 滑动途中：看到什么点到什么
    return NSMakePoint(p.x, self.bounds.size.height - p.y + shifted);
}
// 换成图层坐标，四边对齐到像素：键宽不是整数点，不对齐的话键边和字都发虚
- (CGRect)layerRect:(NSRect)r {
    CGFloat s = builtScale, x0 = round(NSMinX(r) * s) / s, x1 = round(NSMaxX(r) * s) / s;
    CGFloat y0 = round((builtSize.height - NSMaxY(r)) * s) / s, y1 = round((builtSize.height - NSMinY(r)) * s) / s;
    return CGRectMake(x0, y0, x1 - x0, y1 - y0);
}
- (void)addKey:(const Key *)k cell:(NSRect)cell {
    if (count == MAX_KEYS) return;
    keys[count] = k;
    cells[count++] = cell;
}
- (void)layOutCells {
    count = 0;
    CGFloat w = builtSize.width - 2 * PAD;
    if (builtPad) {
        CGFloat u = w / 4, rh = (builtSize.height - 2 * PAD) / 4;
        for (int i = 0; i < N(PADKEYS); i++) {
            const PadKey *p = &PADKEYS[i];
            [self addKey:&p->k cell:NSMakeRect(PAD + p->col * u, PAD + p->row * rh, u, p->rows * rh)];
        }
        return;
    }
    CGFloat u = w / 15, rh = (builtSize.height - BAR - PAD) / 5;
    for (int r = 0; r < 5; r++) {
        CGFloat x = PAD;
        for (int i = 0; i < COUNTS[r]; i++) {
            [self addKey:&ROWS[r][i] cell:NSMakeRect(x, BAR + r * rh, ROWS[r][i].w * u, rh)];
            x += ROWS[r][i].w * u;
        }
    }
}

// ---- 位图（标签、键帽）----
- (id)imageOfSize:(NSSize)z draw:(void (^)(void))draw {
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef c = CGBitmapContextCreate(NULL, (size_t)MAX(1, ceil(z.width * builtScale)),
                                           (size_t)MAX(1, ceil(z.height * builtScale)), 8, 0, space,
                                           (CGBitmapInfo)kCGImageAlphaPremultipliedFirst | kCGBitmapByteOrder32Host);
    CGColorSpaceRelease(space);
    if (!c) return nil;
    CGContextScaleCTM(c, builtScale, builtScale);
    CGContextSetShouldSmoothFonts(c, false);        // 透明底上只能用灰度抗锯齿
    [NSGraphicsContext saveGraphicsState];
    NSGraphicsContext.currentContext = [NSGraphicsContext graphicsContextWithCGContext:c flipped:NO];
    draw();
    [NSGraphicsContext restoreGraphicsState];
    id image = CFBridgingRelease(CGBitmapContextCreateImage(c));
    CGContextRelease(c);
    return image;
}
- (NSColor *)ink:(CGFloat)a { return [NSColor colorWithWhite:builtDark ? 1 : 0 alpha:a]; }
- (NSDictionary *)font:(CGFloat)size alpha:(CGFloat)a {
    return @{NSFontAttributeName: [NSFont systemFontOfSize:size], NSForegroundColorAttributeName: [self ink:a]};
}
- (id)label:(NSString *)key make:(id (^)(void))make {
    id image = labels[key];
    if (image) return image;
    if (labels.count >= LABEL_CACHE_MAX) [labels removeAllObjects];     // 正在用的由图层持有，不受影响
    image = make();
    if (image) labels[key] = image;
    return image;
}
- (id)text:(NSString *)s size:(CGFloat)size alpha:(CGFloat)a {
    if (!s.length) return nil;
    return [self label:[NSString stringWithFormat:@"t%.1f/%.2f/%@", size, a, s] make:^id {
        NSDictionary *f = [self font:size alpha:a];
        return [self imageOfSize:[s sizeWithAttributes:f] draw:^{ [s drawAtPoint:NSZeroPoint withAttributes:f]; }];
    }];
}
// 符号键像实体键盘一样标两行：上档字符在上。高就是键高，两行各自居中在 23%、68% 处
- (id)text:(NSString *)s under:(NSString *)up size:(CGFloat)size height:(CGFloat)h {
    return [self label:[NSString stringWithFormat:@"u%@\n%@", s, up] make:^id {
        NSDictionary *f = [self font:size * 0.86 alpha:1], *g = [self font:MAX(size * 0.58, 9) alpha:0.6];
        NSSize a = [s sizeWithAttributes:f], b = [up sizeWithAttributes:g];
        CGFloat w = MAX(a.width, b.width);
        return [self imageOfSize:NSMakeSize(w, h) draw:^{
            [up drawAtPoint:NSMakePoint((w - b.width) / 2, h * 0.77 - b.height / 2) withAttributes:g];
            [s drawAtPoint:NSMakePoint((w - a.width) / 2, h * 0.32 - a.height / 2) withAttributes:f];
        }];
    }];
}
- (id)symbol:(NSString *)name size:(CGFloat)size color:(NSColor *)color tag:(NSString *)tag {
    return [self label:[NSString stringWithFormat:@"s%.1f/%@/%@", size, tag, name] make:^id {
#ifdef REFRACT_MACOS11
        NSImage *i = OSKSymbol(name, size, color);
#else
        NSImageSymbolConfiguration *c = [[NSImageSymbolConfiguration configurationWithPointSize:size
                                                                                         weight:NSFontWeightRegular]
            configurationByApplyingConfiguration:[NSImageSymbolConfiguration configurationWithPaletteColors:@[color]]];
        NSImage *i = [[NSImage imageWithSystemSymbolName:name accessibilityDescription:nil] imageWithSymbolConfiguration:c];
#endif
        if (!i) return nil;
        return [self imageOfSize:i.size draw:^{
            [i drawInRect:NSMakeRect(0, 0, i.size.width, i.size.height)];
        }];
    }];
}
// 键帽 14×16 点：圆角 6，下沿 1 点细影；横竖中间 2 点拉伸（contentsCenter）。iPadOS 键盘的配色
- (void)makeCaps {
    NSColor *fills[CAP_COUNT] = {
        [CAP_KEY] = builtDark ? [NSColor colorWithWhite:0.42 alpha:1] : NSColor.whiteColor,
        [CAP_FN] = builtDark ? [NSColor colorWithWhite:0.27 alpha:1]
                             : [NSColor colorWithRed:0.67 green:0.69 blue:0.74 alpha:1],
        [CAP_ON] = NSColor.whiteColor,
    };
    NSColor *shade = [NSColor colorWithWhite:0 alpha:builtDark ? 0.45 : 0.28];
    for (int i = 0; i < CAP_COUNT; i++) {
        NSColor *fill = fills[i];
        capImages[i] = [self imageOfSize:NSMakeSize(14, 16) draw:^{
            [shade setFill];
            [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(0, 0, 14, 15) xRadius:6 yRadius:6] fill];
            [fill setFill];
            [[NSBezierPath bezierPathWithRoundedRect:NSMakeRect(0, 1, 14, 15) xRadius:6 yRadius:6] fill];
        }];
    }
}

// ---- 图层 ----
- (CALayer *)addLayer {
    CALayer *l = [CALayer layer];
    l.contentsScale = builtScale;
    [stage addSublayer:l];
    return l;
}
// 放一张标签：按位图大小居中在 cell 里，对齐到像素
- (void)put:(id)image on:(CALayer *)l in:(NSRect)cell {
    if (l.contents == image) return;
    l.contents = image;
    if (!image) return;
    CGFloat s = builtScale, w = CGImageGetWidth((__bridge CGImageRef)image) / s,
            h = CGImageGetHeight((__bridge CGImageRef)image) / s;
    l.frame = CGRectMake(round((NSMidX(cell) - w / 2) * s) / s,
                         round((builtSize.height - NSMidY(cell) - h / 2) * s) / s, w, h);
}
- (BOOL)systemDark {
    return [[self.effectiveAppearance bestMatchFromAppearancesWithNames:@[NSAppearanceNameAqua, NSAppearanceNameDarkAqua]]
        isEqual:NSAppearanceNameDarkAqua];
}
// 样子、大小、像素倍数、深浅外观变了才重铺。收起时不铺，显示时再说
- (void)rebuildIfNeeded {
    CGFloat s = self.window.backingScaleFactor ?: 2;
    BOOL dark = [self systemDark];
    NSSize z = NSMakeSize(self.bounds.size.width, self.bounds.size.height - strip);
    if (!_open || (count && builtPad == _pad && builtDark == dark && builtScale == s && NSEqualSizes(builtSize, z))) return;
    [self cancelTouch];                             // 手指下的键要换地方了
    builtPad = _pad, builtDark = dark, builtScale = s, builtSize = z;
    [labels removeAllObjects];                      // 字号、颜色都变了
    [CATransaction begin];
    CATransaction.disableActions = YES;
    CALayer *root = stage;
    root.sublayers = nil;
    root.contentsScale = s;
    [self placeStage];
    // 底色不透明：下面的内容不用透过来混合
    BOOL square = !_pad && self.scale == 2;
    root.cornerRadius = square ? 0 : 14;
    root.backgroundColor = (dark ? [NSColor colorWithWhite:0.13 alpha:1]
                                 : [NSColor colorWithRed:0.82 green:0.83 blue:0.86 alpha:1]).CGColor;
    root.borderWidth = 1 / s;                       // 代替窗口阴影，和后面的窗口分开
    root.borderColor = [self ink:0.18].CGColor;
    [self applyOpaque];
    [self makeCaps];
    [self layOutCells];
    for (int i = 0; i < count; i++) {
        CALayer *l = capLayers[i] = [self addLayer];
        l.contentsCenter = CGRectMake(6.0 / 14, 7.0 / 16, 2.0 / 14, 2.0 / 16);
        CGRect r = [self layerRect:NSInsetRect(cells[i], GAP, GAP)];
        r.origin.y -= 1, r.size.height += 1;        // 下沿的细影
        l.frame = r;
    }
    flash = [self addLayer];                        // 在键帽之上、标签之下：高亮不盖字
    flash.backgroundColor = [NSColor colorWithWhite:0.5 alpha:0.6].CGColor;
    flash.cornerRadius = 6;
    flash.opacity = 0;
    for (int i = 0; i < count; i++) labelLayers[i] = [self addLayer];
    if (!_pad) {
        CALayer *grip = [self addLayer];            // 拖动条
        grip.backgroundColor = [self ink:0.3].CGColor;
        grip.cornerRadius = 2;
        grip.frame = [self layerRect:NSMakeRect(z.width / 2 - 22, BAR / 2 - 2, 44, 4)];
        [self put:[self symbol:@"textformat.size" size:14 color:[self ink:0.7] tag:@"bar"] on:[self addLayer]
               in:[self sizeRect]];
        [self put:[self symbol:@"keyboard.chevron.compact.down" size:15 color:[self ink:0.7] tag:@"bar"]
               on:[self addLayer] in:[self hideRect]];
    }
    [self refresh:YES];
    [CATransaction commit];
}
- (void)setFrameSize:(NSSize)z {
    [super setFrameSize:z];
    [self rebuildIfNeeded];
    [self placeStage];
}
- (void)viewDidChangeBackingProperties {            // 换到别的倍数的屏幕
    [super viewDidChangeBackingProperties];
    [self rebuildIfNeeded];
}
- (void)viewDidChangeEffectiveAppearance {
    [super viewDidChangeEffectiveAppearance];
    [self rebuildIfNeeded];
}

// ---- 标签 ----
- (UInt32)mods { return (shift ? shiftKey : 0) | (caps ? alphaLock : 0) | (opt ? optionKey : 0); }
- (BOOL)isLetter:(const Key *)k {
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
- (id)imageFor:(const Key *)k on:(BOOL)on rect:(NSRect)rect {
    CGFloat rows = builtPad ? 4 : 5, h = (builtSize.height - (builtPad ? PAD : BAR) - PAD) / rows;
    CGFloat big = MIN(h * 0.48, 26);                // 按一行的高算：数字小键盘的换行键占三行，字不跟着变大
    if (k->n) {
        NSString *n = @(k->n);
        if (k->code == kVK_Escape) return [self text:n size:big * 0.72 alpha:1];
        if (k->code == kVK_Space) return [self text:gSourceName size:MAX(big * 0.5, 9) alpha:0.5];
        return [self symbol:on && k->kind <= K_CAPS ? [n stringByAppendingString:@".fill"] : n
                       size:big * (k->code >= kVK_LeftArrow ? 0.5 : 0.74) color:on ? NSColor.blackColor : [self ink:1]
                        tag:on ? @"on" : @""];
    }
    NSString *main = charFor(k, [self mods]), *up = charFor(k, shiftKey);
    if (shift || opt || [self isLetter:k] || !up.length || [up isEqual:main]) return [self text:main size:big alpha:1];
    return [self text:main under:up size:big height:rect.size.height];
}
// 修饰键、布局变了：只换图层的 contents。chars：字符键的标签也可能变了
- (void)refresh:(BOOL)chars {
    [CATransaction begin];
    CATransaction.disableActions = YES;
    for (int i = 0; i < count; i++) {
        const Key *k = keys[i];
        BOOL on = [self latched:k], character = !k->n || k->code == kVK_Space;
        id cap = capImages[on ? CAP_ON : character ? CAP_KEY : CAP_FN];     // 按住的修饰键变白，同 iPadOS
        if (capLayers[i].contents != cap) capLayers[i].contents = cap;
        if (chars || !character) {
            NSRect r = NSInsetRect(cells[i], GAP, GAP);
            [self put:[self imageFor:k on:on rect:r] on:labelLayers[i] in:r];
        }
    }
    [CATransaction commit];
}

// ---- 按键 ----
// 一次触摸：按下只高亮手指下的键，手指可以滑到别的键（高亮跟着走），抬起时发手指下那个键（keyDown + keyUp），
// 滑出键盘作废。按住同一个键不动超过 REPEAT_DELAY 就转成真正按下（keyDown），之后发自动重复事件，抬起发 keyUp：
// 删除、方向键连发，字母键由系统弹出重音字符选单。删除和方向键按下就发 keyDown。修饰键、🌐、收起在按下时生效。
// 按下高亮、按住连发要靠触摸插件在键盘区域里按下即按左键（osk_regions.m）；区域外的长按是右键，也当左键处理（兜底）
- (const Key *)hit:(NSPoint)p rect:(NSRect *)rect {
    for (int i = 0; i < count; i++) {
        if (!NSPointInRect(p, cells[i])) continue;
        *rect = NSInsetRect(cells[i], GAP, GAP);
        return keys[i];
    }
    return NULL;
}
- (void)post:(int)code down:(BOOL)isDown repeat:(BOOL)again {
    CGEventFlags f = 0;
    if (shift) f |= kCGEventFlagMaskShift;
    if (caps) f |= kCGEventFlagMaskAlphaShift;
    if (ctrl) f |= kCGEventFlagMaskControl;
    if (opt) f |= kCGEventFlagMaskAlternate;
    if (cmd) f |= kCGEventFlagMaskCommand;
    // 实体键盘的方向键总带这两位，系统快捷键（⌃← ⌃→ 切空间、⌃↑ 调度中心）连这两位一起比对，只带 ⌃ 会认不出
    if (code >= kVK_LeftArrow && code <= kVK_UpArrow) f |= kCGEventFlagMaskSecondaryFn | kCGEventFlagMaskNumericPad;
    // 不预先建 CGEventSource：开机早期建的源在会话建好后失效，再用时 SkyLight 清理旧源死锁在自己的锁上（风火轮）
    CGEventRef e = CGEventCreateKeyboardEvent(NULL, (CGKeyCode)code, isDown);
    if (!e) return;
    CGEventSetFlags(e, f);
    if (again) CGEventSetIntegerValueField(e, kCGKeyboardEventAutorepeat, 1);
    if (isDown && !again) OSKInputNoteKey((CGKeyCode)code, f);      // 切输入法时要知道是不是正在组字
    CGEventPost(kCGHIDEventTap, e);
    CFRelease(e);
}
- (void)flashIn:(NSRect)r {
    [CATransaction begin];
    CATransaction.disableActions = YES;
    [flash removeAllAnimations];
    flash.frame = [self layerRect:r];
    flash.opacity = 1;
    [CATransaction commit];
}
- (void)flashOut {
    if (flash.opacity == 0) return;                 // 修饰键不闪：变白就是反馈
    CABasicAnimation *a = [CABasicAnimation animationWithKeyPath:@"opacity"];
    a.fromValue = @1;
    a.toValue = @0;
    a.duration = 0.15;
    [CATransaction begin];
    CATransaction.disableActions = YES;
    flash.opacity = 0;
    [flash addAnimation:a forKey:@"fade"];
    [CATransaction commit];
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
    BOOL chars = shift || opt;
    shift = ctrl = opt = cmd = NO;
    [self refresh:chars];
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
    BOOL character = down->kind == K_CHAR;
    if (character && !held) {
        if (!pressed) [self finishTouch];
        else [self holdDown:REPEAT_INTERVAL];       // 按住不动：转成按下，马上开始重复（重音选单要靠重复事件）
        return;
    }
    if (!pressed || NSProcessInfo.processInfo.systemUptime - heldSince > REPEAT_MAX) {
        [self cancelTouch];
        return;
    }
    if (character && !(cmd || ctrl)) [self post:heldCode down:YES repeat:YES];
    [self arm:character ? REPEAT_INTERVAL : REPEAT_DELAY];      // 修饰键、🌐 只为发现丢了的松开，把高亮收掉
}
// 抬起：已按下的发 keyUp；还没按下的发一次完整的按键。修饰键、🌐 按下时已经生效，只收高亮
- (void)finishTouch {
    tracking = viaRight = NO;
    [self disarm];
    const Key *k = down;
    BOOL wasHeld = held;
    down = NULL;
    held = NO;
    if (!k) return;
    [self flashOut];
    if (k->kind != K_CHAR) return;
    int code = wasHeld ? heldCode : keyCode(k);
    if (!wasHeld) [self post:code down:YES repeat:NO];
    [self post:code down:NO repeat:NO];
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
// 按下就生效的（修饰键、🌐、大小、收起、全键盘）一次点按不能算两次：手指接触面抖动、或一根手指被认成两个触点时，
// 插件会在同一处紧接着松开再按下（press_rollover）；兜底的右键也可能跟在左键后面。只看事件自带的时间，主线程卡顿
// 不影响判断；手指真的连点两下，中间抬起的时间比 BOUNCE 长，照算两次。字符键不管，免得吞掉很快的连击
- (BOOL)bounced:(NSEvent *)e at:(NSPoint)p {
    if (liftedAt < 0) return NO;
    NSTimeInterval gap = e.timestamp - liftedAt;
    if (e.type == NSEventTypeRightMouseDown) return gap < RIGHT_BOUNCE;
    return gap < BOUNCE && hypot(p.x - liftedPoint.x, p.y - liftedPoint.y) < BOUNCE_RADIUS;
}
- (void)lifted:(NSEvent *)e {
    liftedAt = e.timestamp;
    liftedPoint = [self pointOf:e];
}
- (void)mouseDown:(NSEvent *)e {
    NSPoint p = [self pointOf:e];
    [self cancelTouch];                             // 上一次触摸没收到抬起（不该发生）：先收尾
    if (!_open) return;
    if (!builtPad && p.y < BAR) {
        BOOL hide = NSPointInRect(p, [self hideRect]), size = NSPointInRect(p, [self sizeRect]);
        if (hide || size) {
            if ([self bounced:e at:p]) return;
            if (hide) [self dismiss];
            else [self applyScale:(self.scale + 1) % 3];
        } else if (e.type == NSEventTypeLeftMouseDown && !animating) {  // 动画收尾要摆窗口，途中拖会打架
            [self.window performWindowDragWithEvent:e];
        }
        return;
    }
    NSRect r;
    const Key *k = [self hit:p rect:&r];
    if (!k || (k->kind != K_CHAR && [self bounced:e at:p])) return;
    if (k->kind == K_HIDE) { [self dismiss]; return; }
    if (k->kind == K_FULL) { [self setPad:NO]; return; }
    tracking = YES;
    down = k;
    heldSince = NSProcessInfo.processInfo.systemUptime;
    if (k->kind == K_CHAR) {
        [self flashIn:r];
        if (firesOnPress(k)) [self holdDown:REPEAT_DELAY];
        else [self arm:REPEAT_DELAY];
        return;
    }
    [self arm:REPEAT_DELAY];
    switch (k->kind) {
    case K_SHIFT: shift = !shift; break;
    case K_CAPS: caps = !caps; break;
    case K_CTRL: ctrl = !ctrl; break;
    case K_OPT: opt = !opt; break;
    case K_CMD: cmd = !cmd; break;
    case K_GLOBE: {
        [self flashIn:r];                           // 先亮：切换要等系统，手指马上有反馈
        __weak Board *weakSelf = self;
        OSKInputNext(^{ [weakSelf layoutChanged]; });
        return;
    }
    default: break;
    }
    [self refresh:k->kind == K_SHIFT || k->kind == K_CAPS || k->kind == K_OPT];
}
- (void)mouseDragged:(NSEvent *)e {
    if (!tracking) return;
    NSPoint p = [self pointOf:e];
    if (!NSPointInRect(p, (NSRect){NSZeroPoint, builtSize})) {      // 滑出键盘：这次触摸作废
        [self cancelTouch];
        return;
    }
    if (held || (down && down->kind != K_CHAR)) return;     // 已经按下的键、已经生效的修饰键不跟着滑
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
    [self lifted:e];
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
    [self lifted:e];
    if (!tracking || !viaRight) return;
    viaRight = NO;
    [self finishTouch];
}
@end

// ---- 锁屏 ----
// 手动锁屏：loginwindow 锁屏/解锁时发分布式通知 com.apple.screenIsLocked / screenIsUnlocked（日志里的
// "Sending com.apple.screenIsLocked"）。会话字典的 CGSSessionScreenIsLocked 见 lockedAtLaunch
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

// ---- 用户在不在操作 ----
// PowerChime 决定要不要画充电提示、loginwindow 决定要不要建锁屏界面，看的都是它（见 osk_visibility.m）。
// IOKit 导出但没有公开头文件，dlsym 取；取不到时按"亮屏一会儿之后算有人"处理（见 waitTimer）
static bool (*gUserIsActive)(void);
static BOOL watchUser(void (^changed)(BOOL active)) {
    void *(*schedule)(dispatch_queue_t, void (^)(bool)) =
        (void *(*)(dispatch_queue_t, void (^)(bool)))dlsym(RTLD_DEFAULT, "IOPMScheduleUserActiveChangedNotification");
    gUserIsActive = (bool (*)(void))dlsym(RTLD_DEFAULT, "IOPMUserIsActive");
    return schedule && gUserIsActive && schedule(dispatch_get_main_queue(), ^(bool active) { changed(active); });
}

// ---- 现在锁着没有 ----
// loginwindow 除了发通知，还把锁屏状态写进 Darwin 通知的状态值（-[SessionAgentNotificationCenter
// setNotifySharedSpace:key:toValue:]，1 / 0），后启动的进程也读得到。它说的是在控制台上的那个会话。
// 返回 -1 = 读不到
static int consoleState(const char *name) {
    int token;
    uint64_t value = 0;
    if (notify_register_check(name, &token) != NOTIFY_STATUS_OK) return -1;
    uint32_t r = notify_get_state(token, &value);
    notify_cancel(token);
    return r == NOTIFY_STATUS_OK ? value != 0 : -1;
}
static int screenLockedNow(void) { return consoleState("com.apple.sessionagent.screenIsLocked"); }
// 启动时锁着没有：会话字典的 CGSSessionScreenIsLocked 只在锁着时才有（上游 #85 上机的结论，早先的实测记录是没有这个键），
// 所以再看 loginwindow 的状态值，两个信号有一个说锁着就算
static BOOL sessionOnConsole(void) {                // 快速用户切换后，后台会话不算
    NSDictionary *session = CFBridgingRelease(CGSessionCopyCurrentDictionary());
    return [session[(__bridge NSString *)kCGSessionOnConsoleKey] boolValue];
}
static BOOL lockedAtLaunch(void) {
    if (!sessionOnConsole()) return NO;             // 状态值说的是控制台上的会话
    NSDictionary *session = CFBridgingRelease(CGSessionCopyCurrentDictionary());
    return screenLockedNow() == 1 || [session[@"CGSSessionScreenIsLocked"] boolValue];
}
static int lockUIShownNow(void) { return consoleState("com.apple.sessionagent.screenLockUIIsShowing"); }

// ---- 主控：把系统通知变成状态机的事件，按结果显示、收起 ----
#define SETTLE_SECURE 0.35      // 秒：锁屏/登录界面自己还在淡入，等它显现再出键盘
#define SETTLE 0.15             // 秒：其余场合，等亮屏、解锁的切换过去
#define UI_TIMEOUT 6.0          // 秒：有人在操作却等不到"界面已显示"的通知，最多等这么久（A8X 上建锁屏界面可能要几秒）
#define UI_TIMEOUT_LOGIN 4.0    // 登录窗口建得慢一些；也可能我们起来时它早显示过了
#define USER_TIMEOUT 30.0       // 秒：亮屏后没人操作，过这么久再查一次（漏了通知时补上）
#define USER_TIMEOUT_BLIND 5.0  // 取不到"用户在操作"的信号时：充电提示约 4 秒，过后就当有人
#define KEEP_FRONT 2.0          // 秒：登录窗口、设置助理期间隔这么久提到最前一次

@interface Controller : NSObject
@end
@implementation Controller {
    OSKVis _vis;
    OSKVisPhase _phase;
    BOOL _started, _revealed;   // _revealed：Show 阶段的等待也过了，键盘和按钮可以在屏幕上
    BOOL _locked, _shielded;    // 已经按这个状态设好了窗口（状态机里的可能刚变）
    BOOL _hasUserSignal, _heardUser;    // _heardUser：信号来过。之前 gUserIsActive 只是没初始化的缓存，说"没人"不能信
    NSTimer *_wait, *_keepFront;
    id _touchMonitor;
    dispatch_source_t _setupWatch;
    NSPanel *_panel;
    Board *_board;
    OSKLauncher *_launcher;
}
// setup：设置助理阶段；menuBar：普通用户的会话，有菜单栏按钮
- (instancetype)initLogin:(BOOL)login setup:(BOOL)setup menuBar:(BOOL)menuBar {
    if ((self = [super init])) {
        _panel = OSKMakePanel();
        _panel.hasShadow = NO;          // 阴影是面板外一大圈半透明混合；用一像素描边代替（见 rebuildIfNeeded）
        _board = [[Board alloc] initWithFrame:NSMakeRect(0, 0, 100, 100)];
        _panel.contentView = _board;
        _board.passwordEntry = login;
        if (login) [_board setPad:OSKPasswordPad()];
        _shielded = login || setup;
        __weak Controller *weakSelf = self;
        __weak Board *weakBoard = _board;
        _launcher = [[OSKLauncher alloc] initWithMenuBar:menuBar action:^{ [weakBoard toggle]; }
                                                    menu:^NSMenu *{ return [weakSelf scaleMenu]; }];
        _launcher.onShowWhileLocked = ^(NSWindow *window) { raiseOverLockScreen(window); };
        _board.onChange = ^{ [weakSelf boardChanged]; };
        _board.onUser = ^(BOOL open) { [weakSelf userOpened:open]; };
        [NSNotificationCenter.defaultCenter addObserver:_board selector:@selector(windowMoved:)
                                                   name:NSWindowDidMoveNotification object:_panel];
        [_board fit];
        // 登录窗口：默认要键盘。桌面：照上次注销或关机时的样子（偏好 KeyboardVisible，默认收起）。
        // 设置助理：默认收起，等焦点
        _vis = (OSKVis){.login = login, .setup = setup, .secureOpen = YES,
                        .desktopOpen = [OSKDefaults() boolForKey:@"KeyboardVisible"],
                        .awake = YES, .present = !CGDisplayIsAsleep(CGMainDisplayID())};
        [self watchDisplayAndLock];
        [self adoptLock];
        if (setup) [self watchSetup:login || menuBar];
        [self apply];
    }
    return self;
}

// ---- 事件来源 ----
- (void)watchDisplayAndLock {
    __weak Controller *weakSelf = self;
    NSNotificationCenter *wc = NSWorkspace.sharedWorkspace.notificationCenter;
    [wc addObserverForName:NSWorkspaceScreensDidSleepNotification object:nil queue:nil
                usingBlock:^(NSNotification *n __unused) { [weakSelf on:OSKDisplayAsleep]; }];
    [wc addObserverForName:NSWorkspaceScreensDidWakeNotification object:nil queue:nil
                usingBlock:^(NSNotification *n __unused) { [weakSelf on:OSKDisplayAwake]; }];
    _hasUserSignal = watchUser(^(BOOL active) { [weakSelf heardUser:active]; });
    // 要求立即投递：NSApplication 不在前台时会挂起普通的分布式通知
    for (NSString *name in @[@"com.apple.screenIsLocked", @"com.apple.screenIsUnlocked",
                             @"com.apple.screenLockUIIsShown", @"com.apple.screenLockUIIsHidden",
                             @"com.apple.SecurityAgent.consoleLogin.UIShown"])
        [NSDistributedNotificationCenter.defaultCenter addObserver:self selector:@selector(loginwindowNote:) name:name object:nil
                                                suspensionBehavior:NSNotificationSuspensionBehaviorDeliverImmediately];
    if (_vis.login) {
        int token;
        notify_register_dispatch("com.apple.system.loginwindow.loginUIUp", &token, dispatch_get_main_queue(),
                                 ^(int t __unused) { [weakSelf on:OSKUIShown]; });
    }
}
- (void)heardUser:(BOOL)active {
    _heardUser = YES;
    [self on:active ? OSKUserActive : OSKUserInactive];
}
// 锁着的时候键盘进程崩溃重启：锁屏通知早发过了，不补上的话窗口留在桌面层，锁屏上没有键盘可用，密码也输不了
- (void)adoptLock {
    if (_vis.login || !lockedAtLaunch()) return;
    BOOL present = _vis.present;
    OSKVisStep(&_vis, OSKLocked, 0);
    if (lockUIShownNow() == 1) OSKVisStep(&_vis, OSKUIShown, 0);
    _vis.present = present;                         // 界面是以前显示的，不说明现在有人
}
- (void)loginwindowNote:(NSNotification *)n {
    NSString *name = n.name;
    if ([name isEqualToString:@"com.apple.screenIsLocked"]) [self on:OSKLocked];
    else if ([name isEqualToString:@"com.apple.screenLockUIIsShown"]) {
        if (_vis.locked || screenLockedNow() != 0) [self on:OSKUIShown];   // 解锁后才送到的不理，否则桌面被当成锁屏
    }
    else if ([name isEqualToString:@"com.apple.screenLockUIIsHidden"]) [self on:OSKUIHidden];
    else if ([name isEqualToString:@"com.apple.screenIsUnlocked"]) {
        notify_post("com.refract.unlocked");       // 告诉 kbtoken 看门狗：用户解锁了，Touch ID 锁定可以复位
        [self on:OSKUnlocked];
    } else if (_vis.login) [self on:OSKUIShown];    // 登录界面的通知，别的会话收到不算
}
// 设置助理：盯输入焦点；ends 时再盯"设置完成"的标记（目录的内容变化通知，不轮询），写下后这个会话换成桌面的行为。
// _mbsetupuser 的会话整个就是设置助理，不用换
- (void)watchSetup:(BOOL)ends {
    __weak Controller *weakSelf = self;
    if (!_vis.login) OSKFocusStart(^(NSUInteger field) { [weakSelf on:OSKFocus field:field]; });
    int fd = ends ? open("/private/var/db", O_EVTONLY) : -1;
    if (fd < 0) return;
    _setupWatch = dispatch_source_create(DISPATCH_SOURCE_TYPE_VNODE, (uintptr_t)fd, DISPATCH_VNODE_WRITE,
                                         dispatch_get_main_queue());
    dispatch_source_set_event_handler(_setupWatch, ^{ [weakSelf checkSetup]; });
    dispatch_source_set_cancel_handler(_setupWatch, ^{ close(fd); });
    dispatch_resume(_setupWatch);
    dispatch_async(dispatch_get_main_queue(), ^{ [weakSelf checkSetup]; });     // 开始盯之前刚好写下的
}
- (void)checkSetup {
    if (!_setupWatch || access(SETUP_DONE, F_OK) != 0) return;
    dispatch_source_cancel(_setupWatch);
    _setupWatch = nil;
    OSKFocusStop();
    [self on:OSKSetupEnded];
}
- (void)userOpened:(BOOL)open {
    // 只记桌面上用户自己选的；锁屏、登录窗口、设置助理里的不算
    if (OSKVisContext(&_vis) == OSKContextDesktop) [OSKDefaults() setBool:open forKey:@"KeyboardVisible"];
    [self on:open ? OSKUserOpen : OSKUserClose];
}

// ---- 状态变了 ----
- (void)on:(OSKVisEvent)event { [self on:event field:0]; }
- (void)on:(OSKVisEvent)event field:(NSUInteger)field {
    if (event == OSKUIShown) [self catchUp:NO];     // 可能比亮屏通知先到；屏幕真亮着才算有人
    OSKVisStep(&_vis, event, field);
    if (event != OSKDisplayAsleep) [self catchUp:event != OSKUserInactive];
    [self apply];
}
// 漏掉的亮屏、有人操作的通知，借别的事件补上。只往"该显示"的方向补：查询结果万一不准，也不会把键盘弄没
- (void)catchUp:(BOOL)user {
    if (!_vis.awake && !CGDisplayIsAsleep(CGMainDisplayID())) OSKVisStep(&_vis, OSKDisplayAwake, 0);
    if (user && _vis.awake && !_vis.present && _hasUserSignal && gUserIsActive()) OSKVisStep(&_vis, OSKUserActive, 0);
}
- (void)apply {
    [self applyMode];
    BOOL keyboard;
    OSKVisPhase phase = OSKVisDecide(&_vis, &keyboard);
    if (!_started || phase != _phase) {
        _started = YES;
        _phase = phase;
        [self enterPhase];
    }
    if (_revealed) [self showKeyboard:keyboard];
}
- (void)enterPhase {
    [_wait invalidate];
    _wait = nil;
    BOOL secure = OSKVisContext(&_vis) == OSKContextSecure;
    if (_phase != OSKPhaseShow) [self conceal:_phase == OSKPhaseWaitUI];
    [self watchTouches:_phase == OSKPhaseAsleep || _phase == OSKPhaseWaitUser];
    switch (_phase) {
    case OSKPhaseAsleep: break;                     // 熄屏：没有任何定时器
    case OSKPhaseWaitUser: [self waitFor:_hasUserSignal && _heardUser ? USER_TIMEOUT : USER_TIMEOUT_BLIND]; break;
    case OSKPhaseWaitUI: [self waitFor:_vis.login ? UI_TIMEOUT_LOGIN : UI_TIMEOUT]; break;
    case OSKPhaseShow: [self waitFor:secure ? SETTLE_SECURE : SETTLE]; break;
    }
}
- (void)waitFor:(NSTimeInterval)seconds {
    __weak Controller *weakSelf = self;
    _wait = [NSTimer timerWithTimeInterval:seconds repeats:NO block:^(NSTimer *t __unused) { [weakSelf waited]; }];
    [NSRunLoop.mainRunLoop addTimer:_wait forMode:NSRunLoopCommonModes];
}
- (void)waited {
    _wait = nil;
    BOOL user = !_hasUserSignal || !_heardUser || gUserIsActive();
    BOOL asleep = CGDisplayIsAsleep(CGMainDisplayID());
    switch (_phase) {
    case OSKPhaseAsleep: break;
    case OSKPhaseWaitUser:                          // 信号说没人就继续藏着：loginwindow 此时也不会建锁屏界面
        if (asleep) [self on:OSKDisplayAsleep];
        else if (user) [self on:OSKUserActive];
        break;
    case OSKPhaseWaitUI:                            // 没人操作（锁着放屏保）时没有界面可等，等人来
        if (asleep) [self on:OSKDisplayAsleep];     // 漏了熄屏通知：别在黑屏上显示
        else [self on:user || _vis.login ? OSKUIOverdue : OSKUserInactive];
        break;
    case OSKPhaseShow:
        if (asleep) [self on:OSKDisplayAsleep];     // 等的这一会儿熄屏了，通知还没到
        else [self reveal];
        break;
    }
}
// 屏幕暗着或没人时的又一道保险：任何触摸都算有人（没有事件就没有开销）
- (void)watchTouches:(BOOL)on {
    if (on == (_touchMonitor != nil)) return;
    if (!on) {
        [NSEvent removeMonitor:_touchMonitor];
        _touchMonitor = nil;
        return;
    }
    __weak Controller *weakSelf = self;
    _touchMonitor = [NSEvent addGlobalMonitorForEventsMatchingMask:NSEventMaskLeftMouseDown | NSEventMaskRightMouseDown
                                                           handler:^(NSEvent *e __unused) {
        [weakSelf on:OSKDisplayAwake];
        [weakSelf on:OSKUserActive];
    }];
}
- (void)reveal {
    BOOL keyboard;
    _revealed = YES;
    OSKVisDecide(&_vis, &keyboard);
    [self showKeyboard:keyboard];                   // 先键盘后按钮：键盘显示时不要按钮的场合，按钮不会先闪一下
    [_launcher setSuppressed:NO animated:YES];
    OSKRegionsRefresh(YES);
    [self keepFront];
}
- (void)conceal:(BOOL)animated {
    _revealed = NO;
    [self keepFront];
    [_launcher setSuppressed:YES animated:animated];
    [_board setOpen:NO animated:animated];
}
- (void)showKeyboard:(BOOL)open {
    if (open && !_board.open && _board.passwordEntry) [_board setPad:OSKPasswordPad()];
    if (open != _board.open) [_board setOpen:open animated:YES];
}
// 登录窗口、设置助理会不断换自己的窗口：显示着的时候隔 2 秒提到最前、核对区域（两个会话交接时会互相清掉），
// 会话没了就退出重来。桌面、锁屏和熄屏时没有这个定时器
- (void)keepFront {
    BOOL want = _revealed && (_vis.login || _vis.setup);
    if (want == (_keepFront != nil)) return;
    [_keepFront invalidate];
    _keepFront = nil;
    if (!want) return;
    __weak Controller *weakSelf = self;
    _keepFront = [NSTimer scheduledTimerWithTimeInterval:KEEP_FRONT repeats:YES block:^(NSTimer *t __unused) {
        if (!onConsole()) exit(1);
        [weakSelf fit];
        [weakSelf raise];
        OSKRegionsRefresh(YES);
    }];
    _keepFront.tolerance = 0.5;
}
// 锁屏、解锁、设置完成：窗口层级、锁屏空间、键盘样子跟着换。都在收起之后换，等 reveal 再出来
- (void)applyMode {
    BOOL locked = _vis.locked, shielded = _vis.login || _vis.setup || locked;
    if (locked != _locked) {
        _locked = locked;
        [self conceal:locked];                      // 锁屏：跟着遮罩一起淡出；解锁：窗口要换空间，立刻收
        _started = NO;                              // 重新走一遍等待
        _board.passwordEntry = locked || _vis.login;
        if (!locked) leaveLockScreen();
        _launcher.locked = locked;
        [_board setPad:_board.passwordEntry && OSKPasswordPad()];   // 数字小键盘不留到桌面
        [self fit];
    }
    if (shielded != _shielded) {
        _shielded = shielded;
        OSKSetShielded(shielded);
        _panel.level = OSKPanelLevel();
        [_launcher applyLevel];
    }
    if (!_vis.setup) [self keepFront];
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
// 设置 App 的"现在显示键盘"：和点浮动按钮一样，经状态机走。通知是全局的：熄着屏、或不是控制台上的会话时不理
- (void)toggle {
    if (_vis.awake && !CGDisplayIsAsleep(CGMainDisplayID()) && sessionOnConsole()) [_board toggle];
}
- (void)reload {
    [OSKDefaults() synchronize];
    CFPreferencesAppSynchronize(CFSTR(OSK_DOMAIN));
    [_board reload];
    [_launcher reload];
}
- (void)boardChanged {
    NSRect frame = [_board regionFrame];
    OSKSetRegion(OSKRegionKeyboard, frame);
    _launcher.keyboardFrame = frame;                // 浮动按钮让开键盘（收起时回到原位）
    if (_launcher.keyboardShown != _board.open) _launcher.keyboardShown = _board.open;
    if (_locked && _board.open) raiseOverLockScreen(_panel);
}
- (void)fit {
    [_board fit];
    [_launcher screenChanged];
}
- (void)screenChanged {
    [self fit];
    [self catchUp:YES];
    [self apply];
}
- (void)raise {
    [_board raise];
    [_launcher raise];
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
        // 普通用户的桌面有菜单栏按钮；登录窗口（root）和设置助理（_mbsetupuser）没有
        BOOL menuBar = !login && getuid() >= 500;
        BOOL setup = (!menuBar && !login) || access(SETUP_DONE, F_OK) != 0;
        if (menuBar && menubar) seedMenuBarDefaults(kCFPreferencesCurrentUser);
        OSKSetShielded(login || setup); // 桌面用状态栏层，登录窗口、设置助理用屏蔽层（见 OSKPanelLevel）
        OSKRegionsStart();
        OSKInputStart();
        Controller *ctl = [[Controller alloc] initLogin:login setup:setup menuBar:menuBar];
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
                                                        object:nil queue:nil usingBlock:^(NSNotification *n __unused) {
            [ctl screenChanged];
            OSKRegionsRefresh(NO);      // 屏幕宽高跟上转屏后，fit 没变位置（180°）的区域也要重新判断
        }];
        NSDistributedNotificationCenter *dnc = NSDistributedNotificationCenter.defaultCenter;
        [dnc addObserver:ctl selector:@selector(layoutChanged:)
                    name:(__bridge NSString *)kTISNotifySelectedKeyboardInputSourceChanged object:nil
      suspensionBehavior:NSNotificationSuspensionBehaviorDeliverImmediately];
        // 设置 App（或命令行）改了偏好、要开关键盘
        int token;
        notify_register_dispatch("com.refract.osk.config", &token, dispatch_get_main_queue(), ^(int t __unused) { [ctl reload]; });
        if (!login)
            notify_register_dispatch("com.refract.osk.toggle", &token, dispatch_get_main_queue(), ^(int t __unused) { [ctl toggle]; });
        if (!login) OSKHoldStart();
        if (!login && sessionOnConsole() && !lockedAtLaunch()) notify_post("com.refract.unlocked");   // Aqua 会话刚起来 = 刚登录；锁屏时重启的不算
        // 切换应用、切空间后仍保持在最前
        NSNotificationCenter *wc = NSWorkspace.sharedWorkspace.notificationCenter;
        for (NSNotificationName name in @[NSWorkspaceDidActivateApplicationNotification,
                                          NSWorkspaceActiveSpaceDidChangeNotification])
            [wc addObserverForName:name object:nil queue:nil usingBlock:^(NSNotification *n __unused) { [ctl raise]; }];
        // 刚登录时登录窗口的键盘可能晚于我们退出、清掉同样位置的区域：启动后核对两次
        for (int64_t delay = 1; delay <= 3; delay += 2)
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, delay * (int64_t)NSEC_PER_SEC), dispatch_get_main_queue(),
                           ^{ OSKRegionsRefresh(YES); });
        [NSApp run];
    }
    return 0;
}
