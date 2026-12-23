// Refract.app 与以 root 运行的小助手 refract-settingsd 之间的接口（NSXPC，Mach 服务 com.refract.settings）。
// 只收白名单里的键和取值，不收路径、命令
#import <Foundation/Foundation.h>
#define HELPER_SERVICE @"com.refract.settings"
#define HELPER_RIGHT "com.refract.settings.ssh"           // 改 SSH 要管理员当场验证
#define TOUCH_PLIST @"/Library/Preferences/com.refract.touch.plist"
#define SSH_MODE_FILE @"/usr/local/etc/refract/ssh-mode"  // all（默认）| usb | off，firstboot.SSHD_SH 读
typedef void (^HelperReply)(NSString *error);             // nil = 成功；否则是 Localizable.strings 里的键，由 App 翻译
@protocol RefractHelper
- (void)setTouch:(NSString *)key value:(NSNumber *)value reply:(HelperReply)reply;       // value 为 nil：恢复默认
- (void)setPower:(NSString *)key minutes:(int)minutes reply:(HelperReply)reply;          // batt | ac | awake
- (void)setPasswordKeyboard:(NSString *)kind reply:(HelperReply)reply;                   // 登录窗口：full | pad
- (void)setSSH:(NSString *)mode authorization:(NSData *)authorization reply:(HelperReply)reply;
@end
