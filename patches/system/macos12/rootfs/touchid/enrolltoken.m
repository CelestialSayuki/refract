// enrolltoken.dylib：注入 biometrickitd，录指纹时把 CredentialSet 换成设备包的 AuthToken。
//
// 系统偏好设置和设置助理都用密码换来的 CredentialSet 授权录入（内圈 enroll、外圈 match），A8X 的 iOS sepOS 不收
// （0x101 / 0x105）。它只认设备包（AKS 句柄 0）：没口令时收空令牌，有口令时要用口令换来的 AuthToken，空的回 -1。
// 口令由 kbtoken 设，只有 root 读得到，所以在这里换；密码在界面那边已经验证过。口令只读、不改。
// 外圈必须用内圈那次的同一个令牌，另取新的回 22，界面随即把刚录的指纹删掉。
#import <Foundation/Foundation.h>
#import <IOKit/IOKitLib.h>
#import <objc/runtime.h>
#include <fcntl.h>
#include <os/log.h>
#include <unistd.h>

static const char *const kPassFile = "/private/var/db/refract-kbtoken";     // 与 kbtoken.c 的 PASS_FILE 一致
enum { kCredentialSet = 0, kAuthToken = 1, kCreateToken = 0x26, kDeviceBag = 0 };

typedef struct { uint32_t type, length; uint8_t bytes[32]; } AuthData;

static uint32_t mint(uint8_t token[16]) {
    char pass[64];
    int fd = open(kPassFile, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    ssize_t n = fd < 0 ? 0 : read(fd, pass, sizeof pass);
    if (fd >= 0) close(fd);
    if (n <= 0) return 0;                                                   // kbtoken 没开：设备包没有口令
    io_service_t service = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleKeyStore"));
    io_connect_t connect = 0;
    kern_return_t rc = IOServiceOpen(service, mach_task_self(), 0, &connect);
    IOObjectRelease(service);
    uint8_t out[64];
    size_t size = sizeof out;
    if (!rc) {
        uint64_t in[4] = {kDeviceBag, 0, (uintptr_t)pass, (uint64_t)n};
        rc = IOConnectCallMethod(connect, kCreateToken, in, 4, NULL, 0, NULL, NULL, out, &size);
        IOServiceClose(connect);
    }
    memset_s(pass, sizeof pass, 0, sizeof pass);
    os_log(OS_LOG_DEFAULT, "refract enrolltoken: device token %x", rc);
    if (rc || size != 16) return 0;
    memcpy(token, out, 16);
    return 16;
}

static AuthData sEnroll = {.type = kAuthToken};     // 最近一次内圈用的
static int (*sParse)(id, SEL, NSDictionary *, AuthData *);

static int parse(id self, SEL cmd, NSDictionary *options, AuthData *auth) {
    int rc = sParse(self, cmd, options, auth);
    if (rc || !auth || auth->type != kCredentialSet || options[@"BKOptionMatchBypassPasscodeBiolockout"]) return rc;
    if (!options[@"BKOptionMatchForExtendEnrollment"]) {
        sEnroll = (AuthData){.type = kAuthToken};
        sEnroll.length = mint(sEnroll.bytes);
    }
    *auth = sEnroll;
    return 0;
}

__attribute__((constructor)) static void install(void) {
    Method m = class_getInstanceMethod(objc_getClass("BiometricKitXPCServer"), NSSelectorFromString(@"parseAuthDict:toAuthData:"));
    if (m) sParse = (void *)method_setImplementation(m, (IMP)parse);
}
