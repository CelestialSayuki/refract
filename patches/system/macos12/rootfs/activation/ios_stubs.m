// iOS 的 mobileactivationd 在 macOS 上缺的库里它实际导入的符号：
//   liblockdown（lockdownd 的通道：checkin 报成功、其余报失败，因为这里没有 lockdownd）、libReverseProxyDevice（反向代理，返回空）、
//   ManagedConfiguration 的 MCProfileConnection（macOS 只有 Catalyst 版，平台不对加载不了；代码里只用 +sharedConnection，
//   返回 nil，之后向 nil 发消息都是空操作）；FindMyDevice 的 FMDFMIPManager（macOS 版没有这个类，见文件末）。
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <mach/mach.h>
#include <servers/bootstrap.h>
#import <objc/runtime.h>
#include <unistd.h>
#include <string.h>
#include <stdlib.h>
#include <sys/stat.h>

// 登记成功（main 里 init_lockdown_server 失败会断言崩溃），但没有 lockdownd，永远不会有消息进来
int lockdown_checkin_xpc() { return 0; }
int lockdown_disconnect() { return -1; }
int lockdown_receive_message() { return -1; }
int lockdown_send_message() { return -1; }
CFDictionaryRef RPCopyProxyDictionaryWithOptions() { return NULL; }
void RPSetLogLevel() {}

@interface MCProfileConnection : NSObject
@end
@implementation MCProfileConnection
+ (id)sharedConnection { return nil; }
@end

// FindMyDevice 的 FMDFMIPManager（macOS 的 FindMyDevice 没有这个类）：激活锁信息（copyFindMyAuthInfo）才用，
// 这里一律当"没有 FindMy 账号/无授权信息"，回调传空。
@interface FMDFMIPManager : NSObject
@end
@implementation FMDFMIPManager
+ (instancetype)sharedInstance { static FMDFMIPManager *m; static dispatch_once_t once; dispatch_once(&once, ^{ m = [self new]; }); return m; }
- (void)activationLockAuthInfoWithCompletion:(void (^)(id, id))completion { if (completion) completion(nil, nil); }
- (id)fmipAccount { return nil; }
@end

// libsystem_containermanager 的系统组目录：macOS 对非系统组返回 UNSUPPORTED，iOS 的守护进程初始化就崩。
// 组目录放在 iOS 同款的 /private/var/containers/Shared/SystemGroup/<标识符>，按需建出来；错误码写 0。
// mad 自己的 main 把错误码当 int（0 = 成功）；FairPlay 内置代码（二进制偏移 0x80000 以后）把它当 8 字节、成功必须等于 1，
// 否则 SUInfo 处理返回 -42908。按调用点所在偏移区分，写对应宽度。
static int g_fairplayd;            // 当前进程是 fairplayd（见文件末的 __progname 构造函数）
#define g_fairplayd_early g_fairplayd
static void set_error(int *error, void *caller) {
    if (!error) return;
    long off = (const char *)caller - (const char *)_dyld_get_image_header(0);
    if (off >= 0x80000 || g_fairplayd_early) *(uint64_t *)error = 1; else *error = 0;
}
static char *group_path(const char *identifier, int *error, void *caller) {
    char path[1024];
    mkdir("/private/var/containers", 0755);
    mkdir("/private/var/containers/Shared", 0755);
    mkdir("/private/var/containers/Shared/SystemGroup", 0755);
    snprintf(path, sizeof path, "/private/var/containers/Shared/SystemGroup/%s", identifier ? identifier : "unknown");
    mkdir(path, 0755);
    set_error(error, caller);
    return strdup(path);
}
char *container_system_group_path_for_identifier(unsigned int user, const char *identifier, int *error) { return group_path(identifier, error, __builtin_return_address(0)); }
// 调用点只传 (uid, &错误码)：容器标识符由库按调用进程自己推出来，这里固定成 mobileactivationd 的系统容器
char *container_system_path_for_identifier(unsigned int user, int *error) {
    // mad 把第二个参数当 int 错误码（0 = 成功）；fairplayd 把它当 8 字节、成功时必须等于 1，否则启动就以 -42306 退出
    const char *dir = g_fairplayd ? "/private/var/containers/Data/System/com.apple.fairplayd"
                                  : "/private/var/containers/Data/System/com.apple.mobileactivationd";
    mkdir("/private/var/containers/Data", 0755);
    mkdir("/private/var/containers/Data/System", 0755);
    mkdir(dir, 0755);
    set_error(error, __builtin_return_address(0));
    return strdup(dir);
}

// iOS 的 kSecUseSystemKeychain 表示“系统 DP 钥匙串”；macOS 的 secd 对 DP+系统钥匙串组合直接报 -50（macOS 的系统钥匙串是另一个文件库）。
// 守护进程的 SecItem 调用经这里转发：带 DP 标志时去掉 kSecUseSystemKeychain，其余原样交给 Security。
extern const CFStringRef kSecUseSystemKeychain;
static void *real(const char *name) {
    static void *h; if (!h) h = dlopen("/System/Library/Frameworks/Security.framework/Security", RTLD_NOW);
    return dlsym(h, name);
}
static CFDictionaryRef mac_query(CFDictionaryRef q) {
    if (!CFDictionaryContainsKey(q, kSecUseDataProtectionKeychain) || !CFDictionaryContainsKey(q, kSecUseSystemKeychain)) return CFRetain(q);
    CFMutableDictionaryRef m = CFDictionaryCreateMutableCopy(NULL, 0, q);
    CFDictionaryRemoveValue(m, kSecUseSystemKeychain);
    return m;
}
OSStatus refract_SecItemCopyMatching(CFDictionaryRef q, CFTypeRef *r) __asm("_SecItemCopyMatching");
OSStatus refract_SecItemCopyMatching(CFDictionaryRef q, CFTypeRef *r) {
    CFDictionaryRef m = mac_query(q); OSStatus s = ((OSStatus (*)(CFDictionaryRef, CFTypeRef *))real("SecItemCopyMatching"))(m, r); CFRelease(m); return s;
}
OSStatus refract_SecItemAdd(CFDictionaryRef q, CFTypeRef *r) __asm("_SecItemAdd");
OSStatus refract_SecItemAdd(CFDictionaryRef q, CFTypeRef *r) {
    CFDictionaryRef m = mac_query(q); OSStatus s = ((OSStatus (*)(CFDictionaryRef, CFTypeRef *))real("SecItemAdd"))(m, r); CFRelease(m); return s;
}
OSStatus refract_SecItemDelete(CFDictionaryRef q) __asm("_SecItemDelete");
OSStatus refract_SecItemDelete(CFDictionaryRef q) {
    CFDictionaryRef m = mac_query(q); OSStatus s = ((OSStatus (*)(CFDictionaryRef))real("SecItemDelete"))(m); CFRelease(m); return s;
}

// MSUDataAccessor 按 DT /chosen 的 boot-uuid / boot-objects-path 找启动票据（<Preboot>/<boot-objects-path>/System/Library/Caches/apticket.der），
// iOS 的 DT 没有这两个属性。不能补进 DT：内核看到 boot-uuid 就按它找根卷，找不到会 panic（cannot find IOAESAccelerator）。
// 所以只在 mad 进程里拦截 +ioreg:property:error:，返回固定值；票据由安装步骤放进系统卷同名目录。
static id (*orig_ioreg)(id, SEL, id, id, NSError **);
static id my_ioreg(id self, SEL sel, id path, id prop, NSError **err) {
    if ([path isEqual:@"IODeviceTree:/chosen"] && ([prop isEqual:@"boot-uuid"] || [prop isEqual:@"boot-objects-path"]))
        return [@"A8A8A8A8-0000-4000-8000-4A3831415354\0" dataUsingEncoding:NSUTF8StringEncoding];
    return orig_ioreg(self, sel, path, prop, err);
}
__attribute__((constructor)) static void mad_msuda(void) {
    if (!dlopen("/System/Library/PrivateFrameworks/MSUDataAccessor.framework/MSUDataAccessor", RTLD_NOW)) return;
    Method m = class_getClassMethod(NSClassFromString(@"MSUDataAccessor"), NSSelectorFromString(@"ioreg:property:error:"));
    if (m) { orig_ioreg = (void *)method_getImplementation(m); method_setImplementation(m, (IMP)my_ioreg); }
}

static void *sysf(const char *n) { return dlsym(RTLD_NEXT, n); }
// com.apple.fairplayd* → com.refract.fairply*（同长度）：iOS 的 fairplayd 只在用户域里用私有名登记，mad 也只找私有名
static const char *fp_name(const char *name, char *buf, size_t n) {
    static const char old[] = "com.apple.fairplayd";
    if (name && !strncmp(name, old, sizeof old - 1) && strlen(name) < n) { snprintf(buf, n, "com.refract.fairply%s", name + sizeof old - 1); return buf; }
    return name;
}
kern_return_t refract_bootstrap_look_up(mach_port_t bp, const char *name, mach_port_t *sp) __asm("_bootstrap_look_up");
kern_return_t refract_bootstrap_look_up(mach_port_t bp, const char *name, mach_port_t *sp) {
    char buf[256]; const char *use = fp_name(name, buf, sizeof buf);
    kern_return_t r = ((kern_return_t (*)(mach_port_t, const char *, mach_port_t *))sysf("bootstrap_look_up"))(bp, use, sp);
    return r;
}
kern_return_t refract_bootstrap_check_in(mach_port_t bp, const char *name, mach_port_t *sp) __asm("_bootstrap_check_in");
kern_return_t refract_bootstrap_check_in(mach_port_t bp, const char *name, mach_port_t *sp) {
    char buf[256]; const char *use = fp_name(name, buf, sizeof buf);
    kern_return_t r = ((kern_return_t (*)(mach_port_t, const char *, mach_port_t *))sysf("bootstrap_check_in"))(bp, use, sp);
    return r;
}

// FairPlay 内置代码按 __progname 放行调用方（白名单里有 mobileactivationd），而 __progname 取自可执行文件路径而非 argv[0]。
// 二进制文件叫 refract-ios-mad / refract-ios-fairplayd，所以在任何代码运行之前把 __progname 改回原名。
#include <mach-o/dyld.h>
extern const char *__progname;
__attribute__((constructor(101))) static void mad_progname(void) {
    char path[1024]; uint32_t n = sizeof path;
    if (_NSGetExecutablePath(path, &n) != 0) return;
    if (strstr(path, "refract-ios-fairplayd")) { __progname = "fairplayd.A2"; g_fairplayd = 1; }
    else if (strstr(path, "refract-ios-mad")) __progname = "mobileactivationd";
}

// Albert 对本机（ProductVersion 如实上报）下发的是旧的 iPhone Activation 证书链（iPhoneCA → iPhone Activation），
// 而 mad 在未激活状态默认用工厂证书（Raptor）验记录，签名永远对不上；这里把 UseFactoryCertificates 固定为 NO，走 /System/Library/Lockdown/iPhoneCA.pem。
#import <objc/runtime.h>
static IMP g_orig_sosk;
static void my_sosk(id self, SEL _cmd, id obj, id key) {
    if ([key isKindOfClass:[NSString class]] && [(NSString *)key isEqualToString:@"UseFactoryCertificates"]) obj = (__bridge id)kCFBooleanFalse;
    ((void (*)(id, SEL, id, id))g_orig_sosk)(self, _cmd, obj, key);
}
__attribute__((constructor)) static void mad_options(void) {
    Method m = class_getInstanceMethod(objc_getClass("__NSDictionaryM"), @selector(setObject:forKeyedSubscript:));
    if (m) g_orig_sosk = method_setImplementation(m, (IMP)my_sosk);
}

// MobileStoreDemoKit：macOS 没有演示机框架；mad 只调 clearOwnershipWarning，演示机归属警告在本机恒为无
@interface MSDKManagedDevice : NSObject
@end
@implementation MSDKManagedDevice
+ (id)sharedInstance { return [[self alloc] init]; }
+ (BOOL)clearOwnershipWarning { return YES; }
- (BOOL)clearOwnershipWarning { return YES; }
@end
