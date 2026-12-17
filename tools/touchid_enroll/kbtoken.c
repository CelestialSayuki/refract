// kbtoken：开机后给 SEP 里的设备钥匙包设一个随机口令（只在 SEP 内存，不落盘，重启即回到无口令），之后常驻看门狗。
// 看门狗（每 2 秒读 SEP 的 SKS 状态）：
//   · 令牌丢了（位 3 空）且没有锁定位：令牌用过/过期，补发（至少隔 3 秒）；
//   · SEP 真的锁定（连续输错，状态里有 0x02/0x04/0x10/0x40/0x100 任一位）：不自动复位（和官方一样要输密码），
//     等解锁事件（refract-osk 在 screenIsUnlocked/登录时发的 com.refract.unlocked，另外也听 loginwindow 的 com.apple.screenIsUnlocked 和 com.apple.sessionDidLogin）再复位。复位 = 设备包锁上再用口令解锁（SEP 重验口令），不行再清口令重设。
// biometrickitd 把真实状态报给 loginwindow（biometrickit.py 只补位 9），所以令牌丢了/锁定时界面会如实提示"需要输入密码"。
// A8X 的 iOS sepOS 只有在设备包有口令时才发 Touch ID 解锁令牌（否则匹配时报 FingerOnTokenExpired）。
// 口令写 /private/var/db/refract-kbtoken（0600，root）：万一设备包被锁，可凭它解开。
// 只在无口令（MKBGetDeviceLockState == 3）时设；已有口令则什么都不做。
// 必须等 biometrickitd 起来后再设：太早设，SEP 不发解锁令牌。
#include <IOKit/IOKitLib.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <string.h>
#include <unistd.h>
#include <notify.h>
#include <CoreFoundation/CoreFoundation.h>
#include <os/log.h>
#include <stdatomic.h>

#define STATIC_LOCKSTATE 0x18a42e3c0ULL    // _MKBGetDeviceLockState（21G115 DSC）
#define STATIC_CHANGE    0x18a4407ecULL    // _aks_change_secret（MobileKeyBag 内部）
#define PASS_FILE "/private/var/db/refract-kbtoken"
typedef int (*change_t)(int, const void *, int, const void *, int, int, void *);

// 读 SEP 的 SKS 状态（Mesa 命令 39，输入 uid 501）；位 3（0x8）= 解锁令牌在。失败返回 -1
static int sks_state(void) {
    io_service_t svc = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("AppleBiometricServices"));
    if (!svc) return -1;
    io_connect_t c;
    if (IOServiceOpen(svc, mach_task_self(), 0, &c)) return -1;
    unsigned char in[12] = {0x42, 0x4d, 39, 0, 1, 0, 0, 0, 0xf5, 0x01, 0, 0}, out[0x40] = {0};
    size_t outn = sizeof out;
    kern_return_t kr = IOConnectCallStructMethod(c, 0, in, sizeof in, out, &outn);
    IOServiceClose(c);
    if (kr || outn < 4) return -1;
    return out[0] | out[1] << 8 | out[2] << 16 | out[3] << 24;
}

#define LOCK_BITS 0x156                                    // 0x02 0x04 0x10 0x40 0x100：BKDevice 映射成"已锁定"的 SEP 状态位
static atomic_int unlocked_event;

// 复位：设备包锁上再用口令解锁——SEP 重新验证口令，清掉 Touch ID 锁定位、重发令牌（实测 0x4c → 0x208，需要 keystore.device 权限）。
// 失败（锁定后没解开）再清口令重设兜底。模板不受影响（bioutil -c 实测仍在）
static void *mkb;
static int rearm(change_t change, const char *pass) {
    int n = (int)strlen(pass);
    int (*lock)(void *) = mkb ? dlsym(mkb, "MKBLockDevice") : NULL;
    int (*unlock)(CFDataRef, void *) = mkb ? dlsym(mkb, "MKBUnlockDevice") : NULL;
    if (lock && unlock) {
        CFDataRef p = CFDataCreate(NULL, (const UInt8 *)pass, n);
        lock(NULL);
        int rc = unlock(p, NULL);
        CFRelease(p);
        if (rc == 0) {
            sleep(1);
            int s = sks_state();
            if (s >= 0 && (s & 0x8) && !(s & LOCK_BITS)) return 0;
        }
    }
    change(0, pass, n, "", 0, 0, NULL);                    // 当前无口令时会失败，忽略
    sleep(1);
    if (change(0, "", 0, pass, n, 0, NULL)) return -1;
    sleep(2);
    return (sks_state() & 0x8) ? 0 : -1;
}

int main(void) {
    void *h = mkb = dlopen("/System/Library/PrivateFrameworks/MobileKeyBag.framework/MobileKeyBag", RTLD_NOW);
    int (*state)(void *) = h ? dlsym(h, "MKBGetDeviceLockState") : NULL;
    if (!state) return 1;
    uintptr_t slide = (uintptr_t)state - STATIC_LOCKSTATE;
    if (slide & 0x3fff) return 2;                          // 不是 21G115 的缓存布局
    change_t change = (change_t)(STATIC_CHANGE + slide);

    int st = -1;
    for (int i = 0; i < 60; i++) {                         // AppleKeyStore 刚起时可能还读不到
        st = state(NULL);
        if (st == 3 || st == 0) break;
        sleep(1);
    }
    char pass[40] = "";
    if (st == 3) {
        // 口令必须设在 biometrickitd 启动之后：它先起来、SEP 的 Touch ID 子系统初始化过，设口令才发解锁令牌
        // （实测：口令设在 biometrickitd 启动前 3 秒 → SEP 状态只有位 9 0x200，指纹报 FingerOnTokenExpired；
        // 之后再设 → 0x008 正常）。biometrickitd 由登录后的 loginwindow/coreauthd 按需拉起，最多等 5 分钟
        for (int i = 0; i < 300; i++) {
            if (system("/usr/bin/pgrep -x biometrickitd >/dev/null 2>&1") == 0) break;
            sleep(1);
        }
        sleep(5);
        if (state(NULL) != 3) return 0;
        strcpy(pass, "rf-");
        unsigned char r[8];
        arc4random_buf(r, sizeof r);
        for (int i = 0; i < 8; i++) sprintf(pass + 3 + 2 * i, "%02x", r[i]);
        int fd = open(PASS_FILE, O_WRONLY | O_CREAT | O_TRUNC, 0600);
        if (fd < 0) return 3;
        write(fd, pass, strlen(pass));
        close(fd);
        // 太早设 SEP 不发令牌（状态缺位 3）。闭环：设完读状态，没有令牌就清掉口令等一会儿再设，最多约 10 分钟
        int ok = 0;
        for (int i = 0; i < 60 && !ok; i++) {
            if (change(0, "", 0, pass, (int)strlen(pass), 0, NULL)) return 4;
            sleep(2);
            if (sks_state() & 0x8) { ok = 1; break; }
            change(0, pass, (int)strlen(pass), "", 0, 0, NULL);
            sleep(8);
        }
        if (!ok) return 5;
    } else {                                               // 守护进程被重拉：沿用已设的口令
        int fd = open(PASS_FILE, O_RDONLY);
        ssize_t n = fd < 0 ? -1 : read(fd, pass, sizeof pass - 1);
        if (fd >= 0) close(fd);
        if (n <= 0) return 0;
        pass[n] = 0;
    }

    int tok;
    notify_register_dispatch("com.apple.screenIsUnlocked", &tok, dispatch_get_global_queue(0, 0), ^(int t) { atomic_store(&unlocked_event, 1); });
    notify_register_dispatch("com.refract.unlocked", &tok, dispatch_get_global_queue(0, 0), ^(int t) { atomic_store(&unlocked_event, 1); });   // refract-osk 在解锁/登录时发
    notify_register_dispatch("com.apple.sessionDidLogin", &tok, dispatch_get_global_queue(0, 0), ^(int t) { atomic_store(&unlocked_event, 1); });
    time_t last = 0;
    for (;; sleep(2)) {
        int s = sks_state();
        if (s < 0) continue;
        int locked = s & LOCK_BITS, missing = !(s & 0x8), event = atomic_exchange(&unlocked_event, 0);
        if (!(missing && !locked) && !(locked && event)) continue;
        if (time(NULL) - last < 3) { if (event) atomic_store(&unlocked_event, 1); continue; }
        last = time(NULL);
        int rc = rearm(change, pass);
        os_log(OS_LOG_DEFAULT, "refract-kbtoken: SEP 状态 %#x（令牌%s，锁定位 %#x，解锁事件 %d）→ 重设口令 %s",
               s, missing ? "丢失" : "在", locked, event, rc ? "失败" : "成功");
    }
}
