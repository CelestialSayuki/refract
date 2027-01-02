// “Intel 应用”页：只有 x86_64 的 Mac 应用交给 Passerelle（用户态翻译器，可选安装）运行。
// 准备一个应用 = 把它的主程序换成 Passerelle 的 arm64 启动器，原来的放在旁边叫 “X.intel”；还原 = 换回来。双击就能打开，系统不用改。
#import <Foundation/Foundation.h>
typedef NS_ENUM(NSInteger, IntelState) { IntelOther, IntelFound, IntelReady };   // 不是 Intel 应用 / 还没准备 / 能打开
BOOL IntelInstalled(void);
IntelState IntelStateOf(NSURL *app);
NSArray<NSURL *> *IntelApps(void);                      // “应用程序”文件夹里的，按名字排
NSString *IntelPrepare(NSURL *app, BOOL on);            // nil = 成功；否则是 Localizable.strings 里的键
