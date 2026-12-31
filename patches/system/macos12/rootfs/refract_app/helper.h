// Refract.app 与以 root 运行的小助手 refract-settingsd 之间的接口（NSXPC，Mach 服务 com.refract.settings）。
// 只收白名单里的键和取值，不收路径、命令
#import <Foundation/Foundation.h>
#define HELPER_SERVICE @"com.refract.settings"
#define HELPER_RIGHT "com.refract.settings.ssh"           // 改 SSH 要管理员当场验证
#define TOUCH_PLIST @"/Library/Preferences/com.refract.touch.plist"
#define SSH_MODE_FILE @"/usr/local/etc/refract/ssh-mode"  // all（默认）| usb | off，firstboot.SSHD_SH 读
#define HOSTS_FILE @"/private/etc/hosts"
#define HOSTS_BEGIN @"# refract-trim begin"            // 屏蔽系统更新的那一段，到 HOSTS_END 为止
#define HOSTS_END @"# refract-trim end"
typedef void (^HelperReply)(NSString *error);             // nil = 成功；否则是 Localizable.strings 里的键，由 App 翻译
@protocol RefractHelper
- (void)setTouch:(NSString *)key value:(NSNumber *)value reply:(HelperReply)reply;       // value 为 nil：恢复默认
- (void)setPower:(NSString *)key minutes:(int)minutes reply:(HelperReply)reply;          // batt | ac | awake
- (void)setPasswordKeyboard:(NSString *)kind reply:(HelperReply)reply;                   // 登录窗口：full | pad
- (void)setService:(NSString *)name on:(BOOL)on reply:(HelperReply)reply;                // RServices 里的一组 | NoUpdates
- (void)setSSH:(NSString *)mode authorization:(NSData *)authorization reply:(HelperReply)reply;
@end

// “后台服务”页的各组（/System/Library 下的 launchd 配置，名称按 21G115 核对过）。没列的是别处要用的：
// 查找：fmfd（共享位置）、searchpartyd（物品）；Siri：assistantd（听写）、siriactionsd（快捷指令）、parsecd（聚焦）；游戏手柄：gamecontrollerd
static inline NSDictionary<NSString *, NSArray<NSString *> *> *RServices(void) {
    return @{
        @"FindMy": @[@"LaunchDaemons/com.apple.icloud.findmydeviced", @"LaunchDaemons/com.apple.findmymac",
                     @"LaunchDaemons/com.apple.findmymacmessenger", @"LaunchAgents/com.apple.findmymacmessenger",
                     @"LaunchAgents/com.apple.icloud.findmydeviced.findmydevice-user-agent"],
        @"ScreenTime": @[@"LaunchAgents/com.apple.ScreenTimeAgent", @"LaunchAgents/com.apple.UsageTrackingAgent",
                         @"LaunchAgents/com.apple.macos.studentd"],
        @"Tips": @[@"LaunchAgents/com.apple.tipsd", @"LaunchAgents/com.apple.gamed"],
        @"Siri": @[@"LaunchAgents/com.apple.Siri.agent", @"LaunchAgents/com.apple.siriknowledged",
                   @"LaunchDaemons/com.apple.siriinferenced", @"LaunchAgents/com.apple.suggestd",
                   @"LaunchAgents/com.apple.reversetemplated", @"LaunchAgents/com.apple.knowledge-agent",
                   @"LaunchAgents/com.apple.proactiveeventtrackerd", @"LaunchAgents/com.apple.parsec-fbf"],
        @"PhotoAnalysis": @[@"LaunchAgents/com.apple.photoanalysisd", @"LaunchAgents/com.apple.mediaanalysisd",
                            @"LaunchDaemons/com.apple.mediaanalysisd"]};
}
static inline NSString *RServicePlist(NSString *job) { return [NSString stringWithFormat:@"/System/Library/%@.plist", job]; }
