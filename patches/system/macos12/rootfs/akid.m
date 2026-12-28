// refract-akid：只在 akd 进程里改 AuthKit 发给服务器的设备型号（<机型> <系统名;版本;build> <客户端>）。
// 系统的 hw.model 是 iPad5,3（kc.hw_model_identifier），但 Apple ID 的 SRP 第一步对"iPad5,3 + macOS"返回
// -7018（服务器校验系统名与 anisette 平台，anisette 是按 macOS 配的），所以 akd 对外仍报板号 J81AP。
// 值来自 /private/var/db/refract-akd-identity.plist（键 model / osName / osVersion / build，缺哪个不改哪个），
// 文件不存在则什么都不改；改完 launchctl kickstart -k gui/<uid>/com.apple.akd 即生效。
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#include <mach-o/dyld.h>
#include <string.h>

static NSDictionary *cfg;
static BOOL done;

static void swap(Class meta, const char *sel, NSString *key) {
    NSString *v = cfg[key];
    if (![v isKindOfClass:NSString.class] || !v.length) return;
    Method m = class_getClassMethod(meta, sel_registerName(sel));
    if (m) method_setImplementation(m, imp_implementationWithBlock(^NSString *(id self) { return v; }));
}

static void try_patch(void) {
    if (done) return;
    Class c = objc_getClass("AKDevice");
    if (!c) return;
    done = YES;
    swap(c, "_hardwareModel", @"model");
    swap(c, "_osName", @"osName");
    swap(c, "_osVersion", @"osVersion");
    swap(c, "_buildNumber", @"build");
}

static void on_image(const struct mach_header *h, intptr_t s) { try_patch(); }

__attribute__((constructor)) static void init(void) {
    const char *name = getprogname();
    if (!name || strcmp(name, "akd")) return;
    cfg = [NSDictionary dictionaryWithContentsOfFile:@"/private/var/db/refract-akd-identity.plist"];
    if (!cfg) return;
    _dyld_register_func_for_add_image(on_image);        // 对已加载的镜像也会回调；AuthKit 一出现就换
}
