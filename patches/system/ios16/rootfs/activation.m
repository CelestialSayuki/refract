// 16 的 mobileactivationd 经 __got 调 SecKeyCopySystemKey；构造函数把主程序 __got 里这一槽换成本函数
// （不依赖 dyld 是否放行 __interpose）。type 2/3 = 已提交/待提交 UIK；type -2 = bump/commit（action 在 x1）。
// 存取引用密钥的部分在 shared/rootfs/activation.h。
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <sys/mman.h>

// SecKeyCopySystemKey 的替身：UIK 两种类型和 bump/commit 走 SEA 引用密钥，其余类型（SIK、DAK…）照旧。
static SecKeyRef refract_copy_system_key(uint32_t type, CFErrorRef *error) {
    if (type != uik_action && type != 2 && type != 3)
        return SecKeyCopySystemKey(type, error);
    SecKeyRef result;
    @autoreleasepool {
        pthread_mutex_lock(&key_lock);
        if (type == uik_action) {
            int status = perform_action((unsigned)(uintptr_t)error);
#ifdef ACTION_RETURNS_BOOL      // 17 的 aks_system_key_operation 返回 BOOL（真为成功），16 返回错误码（0 为成功）
            result = (SecKeyRef)(uintptr_t)(status == 0);
#else
            result = (SecKeyRef)(uintptr_t)(uint32_t)status;
#endif
        } else {
            NSError *failure = nil;
            result = copy_key(type == 2, &failure);
            if (!result && error) *error = (__bridge_retained CFErrorRef)failure;
            if (!result) NSLog(@"RefractUIK: read failed %@ (%ld)", failure.domain, (long)failure.code);
        }
        pthread_mutex_unlock(&key_lock);
    }
    return result;   // 与 SecKeyCopySystemKey 相同，调用者拿 +1
}

__attribute__((constructor))
static void adapter_loaded(void) {
    const struct mach_header_64 *main_image = NULL;
    for (uint32_t i = 0; i < _dyld_image_count(); i++) {
        const struct mach_header *header = _dyld_get_image_header(i);
        if (header && header->filetype == MH_EXECUTE) { main_image = (const void *)header; break; }
    }
    unsigned long size = 0;
    void **got = main_image ? (void **)getsectiondata(main_image, "__DATA_CONST", "__got", &size) : NULL;
    void *original = (void *)&SecKeyCopySystemKey;
    int replaced = 0;
    for (unsigned long i = 0; got && i < size / sizeof(void *); i++) {
        if (got[i] != original) continue;
        uintptr_t page = (uintptr_t)&got[i] & ~(uintptr_t)(getpagesize() - 1);
        if (mprotect((void *)page, getpagesize(), PROT_READ | PROT_WRITE) != 0) {
            NSLog(@"RefractUIK: mprotect failed %d", errno);
            break;
        }
        got[i] = (void *)refract_copy_system_key;
        mprotect((void *)page, getpagesize(), PROT_READ);
        replaced++;
    }
    NSLog(@"RefractUIK: legacy adapter loaded, %d slot(s)", replaced);
}
