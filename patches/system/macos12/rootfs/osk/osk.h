// refract-osk 各部分共用的声明：主程序和键盘（refract-osk.m）、触摸插件区域（osk_regions.m）、
// 菜单栏按钮和浮动圆按钮（osk_launcher.m）、什么时候显示（osk_visibility.m）、动画（osk_motion.m）。
// 编译：-fobjc-arc，arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0（见 patches/system/macos12/rootfs/oobe_keyboard.py）
#import <Cocoa/Cocoa.h>
#import <QuartzCore/QuartzCore.h>

#if __MAC_OS_X_VERSION_MAX_ALLOWED < 120000     // 12.0 之前的 SDK 没声明这两个方法，运行时有
@interface NSImageSymbolConfiguration (MontereyCompat)
+ (instancetype)configurationWithPaletteColors:(NSArray<NSColor *> *)paletteColors;
- (instancetype)configurationByApplyingConfiguration:(NSImageSymbolConfiguration *)configuration;
@end
#endif

// ---- 通用（refract-osk.m）----
#define OSK_SLOP 8.0                // 指针移动超过这个距离（点）才算拖动，否则算点按
#ifndef OSK_DOMAIN                   // 测试时换成别的域，不碰真的偏好
#define OSK_DOMAIN "com.refract.osk"
#endif
NSUserDefaults *OSKDefaults(void);  // 偏好域 com.refract.osk（defaults write com.refract.osk …）
BOOL OSKPasswordPad(void);          // 输密码时先弹数字小键盘（偏好 PasswordKeyboard = pad），默认 full：全键盘
NSString *OSKTr(NSString *en, NSString *fr, NSString *zh);  // 按系统首选语言取英/法/中文
NSPanel *OSKMakePanel(void);        // 不抢焦点、所有空间可见、不进调度中心的置顶无边框面板
NSPoint OSKEventScreenLocation(NSEvent *e);  // 事件发生那一刻的指针位置（AppKit 全局坐标），不受窗口移动、处理延迟影响

// 面板层级：桌面上用状态栏层（在普通窗口、浮动面板、程序坞之上，菜单、弹出菜单之下）；登录窗口、设置助理和
// 锁屏时用屏蔽层（盖过 loginwindow 自己的窗口）。OSKSetShielded 只改以后的默认值，已有面板由调用方重设 level
NSWindowLevel OSKPanelLevel(void);
void OSKSetShielded(BOOL shielded);

// ---- 动画（osk_motion.m）----
// 在 OSKMotion 的 changes 里用：图层属性设成 to，并从 from 动过去
void OSKLayerAnimate(CALayer *layer, NSString *keyPath, id from, id to, NSTimeInterval seconds, CAMediaTimingFunctionName curve);
id OSKLayerNow(CALayer *layer, NSString *keyPath);     // 此刻屏幕上的值（动画途中取插值）
// done 在动画跑完、被顶掉或超时后于主线程调一次：调用方自己用序号认出过期的
void OSKMotion(NSTimeInterval seconds, void (^changes)(void), void (^done)(void));
void OSKAtomically(void (^changes)(void));             // 窗口大小和图层位置同一帧生效，不带动画

// ---- 屏幕键盘区域（osk_regions.m，发给触摸插件 touch_plugin.c）----
// 落在这些区域里的触摸由插件按下即按左键（键盘才能按下高亮、按住连发），区域外仍是"抬手才点、长按右键"。
// frame 是 AppKit 全局坐标（左下角原点、点），NSZeroRect 表示不显示；只在值真的变了时才发通知
typedef NS_ENUM(int, OSKRegion) { OSKRegionKeyboard, OSKRegionButton, OSKRegionCount };
void OSKSetRegion(OSKRegion region, NSRect frame);
void OSKRegionsStart(void);         // 主程序启动时调一次：跟踪转屏状态、会话切换
void OSKRegionsRefresh(BOOL force); // 屏幕参数变了：按当前屏幕重算；force 时不管缓存，重写一遍通知状态
void OSKRegionsClear(void);         // 退出：把仍是本进程写的区域清成 0
BOOL OSKRotationSettling(void);     // 正在转屏（com.refract.display-rotation 位 17），或刚转完不到 1 秒：屏幕与各窗口还在变，
                                    // 遮挡、可见区这类判断先别下结论

// ---- 长按提示圈（osk_hold.m）----
void OSKHoldStart(void);            // 主程序启动时调一次（桌面会话）

// ---- 输入法切换（osk_input.m，🌐 键）；都只在主线程调 ----
void OSKInputStart(void);           // 主程序启动时调一次（登录窗口会话也调，里面自己判断要不要做事）
// 键盘每发出一个按键都报一次（按下时，连发不报）：code、flags 与 CGEvent 上的相同。切换前要等刚打的字母先送到
void OSKInputNoteKey(CGKeyCode code, CGEventFlags flags);
// 切到下一个输入源：正在组字时先把已输入的文本原样留下、关掉候选框，再切。done 在切换有了结果后于主线程调一次
void OSKInputNext(void (^done)(void));

// ---- 什么时候显示（osk_visibility.m）：纯状态机，状态全在 OSKVis 里，不碰系统 ----
typedef NS_ENUM(int, OSKVisEvent) {
    OSKDisplayAsleep, OSKDisplayAwake,
    OSKUserActive, OSKUserInactive,     // IOPM 的"用户在操作"：屏幕自己亮起来（充电提示）时是"不在"
    OSKLocked, OSKUnlocked,
    OSKUIShown, OSKUIHidden,            // 锁屏或登录界面画出来了 / 收掉了
    OSKUIOverdue,                       // 等界面等到了上限：不再等（没有实体键盘，密码界面不能没有键盘）
    OSKSetupEnded,                      // 设置助理做完了
    OSKFocus,                           // 设置助理里的输入焦点换了：field 是输入框编号，0 = 不在输入框里
    OSKUserOpen, OSKUserClose,          // 用户按了浮动按钮、菜单栏按钮、收起键
};
typedef NS_ENUM(int, OSKContext) { OSKContextDesktop, OSKContextSetup, OSKContextSecure };  // Secure：登录窗口、锁屏
typedef NS_ENUM(int, OSKVisPhase) { OSKPhaseAsleep, OSKPhaseWaitUser, OSKPhaseWaitUI, OSKPhaseShow };  // 只有 Show 时才显示东西
typedef struct {
    BOOL login, setup, locked;          // 登录窗口会话（不变）；设置没完成；锁屏
    BOOL awake, present;                // 屏幕亮着；这次亮屏后有人操作过
    BOOL uiShown, uiOverdue;
    BOOL desktopOpen, secureOpen, setupOpen;    // 三种场合各记各的：键盘要不要开着
    BOOL manual;                        // 设置助理里的键盘是用户自己打开的：离开输入框也不收
    NSUInteger field, dismissed;        // 焦点所在的输入框；用户在哪个输入框上收起过
} OSKVis;
void OSKVisStep(OSKVis *s, OSKVisEvent event, NSUInteger field);
OSKContext OSKVisContext(const OSKVis *s);
OSKVisPhase OSKVisDecide(const OSKVis *s, BOOL *keyboard);  // keyboard：显示的话键盘要不要开（不开就只有按钮）
// 盯前台应用的输入焦点（辅助功能）；changed 在主线程调。拿不到就一直不报，键盘由用户用浮动按钮开
void OSKFocusStart(void (^changed)(NSUInteger field));
void OSKFocusStop(void);

// ---- 启动按钮（osk_launcher.m）：菜单栏按钮 + 可拖动的浮动圆按钮 ----
@interface OSKLauncher : NSObject
// menuBar：建菜单栏按钮（设置完成后的桌面）。action：开关键盘；menu：右键（或按住 ⌃ 点）菜单栏按钮时弹出的菜单
- (instancetype)initWithMenuBar:(BOOL)menuBar action:(void (^)(void))action menu:(NSMenu *(^)(void))menu;
@property (nonatomic) BOOL keyboardShown;
@property (nonatomic) NSRect keyboardFrame;     // 键盘停的位置（AppKit 全局坐标，收起时 NSZeroRect）：浮动按钮避开它
@property (nonatomic) BOOL locked;      // 锁屏时菜单栏不可用，只能用浮动按钮
@property (copy) void (^onShowWhileLocked)(NSWindow *window);   // 锁屏时浮动按钮显示出来后调（抬到锁屏空间）
@property (nonatomic) BOOL buttonEnabled;       // 桌面上的浮动按钮（LauncherMode 不是 menubar）；设它会写偏好
- (void)reload;         // 偏好变了：重读并立即套用
- (void)setSuppressed:(BOOL)suppressed animated:(BOOL)animated;   // 一开始是 YES：主程序说可以显示了才出浮动按钮
- (void)screenChanged;
- (void)raise;
- (void)applyLevel;     // 层级默认值（OSKPanelLevel）变了：浮动按钮面板跟着改
@end
