// refract-osk 各部分共用的声明：主程序和键盘（refract-osk.m）、触摸插件区域（osk_regions.m）、
// 菜单栏按钮和浮动圆按钮（osk_launcher.m）。
// 编译：-fobjc-arc，arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0（见 patches/system/macos12/impl/rootfs/oobe_keyboard.py）
#import <Cocoa/Cocoa.h>
#import <QuartzCore/QuartzCore.h>

// ---- 通用（refract-osk.m）----
#define OSK_SLOP 8.0                // 指针移动超过这个距离（点）才算拖动，否则算点按
NSUserDefaults *OSKDefaults(void);  // 偏好域 com.refract.osk（defaults write com.refract.osk …）
BOOL OSKPasswordPad(void);          // 输密码时先弹数字小键盘（偏好 PasswordKeyboard = pad），默认 full：全键盘
NSString *OSKTr(NSString *en, NSString *fr, NSString *zh);  // 按系统首选语言取英/法/中文
NSPanel *OSKMakePanel(void);        // 不抢焦点、所有空间可见、不进调度中心的置顶无边框面板
NSPoint OSKEventScreenLocation(NSEvent *e);  // 事件发生那一刻的指针位置（AppKit 全局坐标），不受窗口移动、处理延迟影响

// 面板层级：桌面上用状态栏层（在普通窗口、浮动面板、程序坞之上，菜单、弹出菜单之下）；登录窗口、设置助理和
// 锁屏时用屏蔽层（盖过 loginwindow 自己的窗口）。OSKSetShielded 只改以后的默认值，已有面板由调用方重设 level
NSWindowLevel OSKPanelLevel(void);
void OSKSetShielded(BOOL shielded);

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
- (void)screenChanged;
- (void)raise;
- (void)applyLevel;     // 层级默认值（OSKPanelLevel）变了：浮动按钮面板跟着改
@end
