// 15：构造时不用做事，SecKeyCopySystemKey 由 __interpose 换掉。存取引用密钥的部分在 shared/rootfs/activation.h。
static const uint32_t copy_uik_flag = 0x40000000;

__attribute__((constructor))
static void adapter_loaded(void) {
    NSLog(@"RefractUIK: legacy adapter loaded");
}

// The daemon's existing Security import is also the entry for two small
// adapters: copy_uik(flag, legacy*, error**) and begin/commit(action).
static SecKeyRef refract_copy_system_key(uint32_t type, CFErrorRef *error, NSError **legacy_error) {
    if (!(type & copy_uik_flag) && type != uik_action && type != 2 && type != 3)
        return SecKeyCopySystemKey(type, error);
    SecKeyRef result;
    NSError *saved_error = nil;
    BOOL adapted_copy = type != uik_action && (type & copy_uik_flag) != 0;
    @autoreleasepool {
        pthread_mutex_lock(&key_lock);
        if (type == uik_action) {
            result = (SecKeyRef)(uintptr_t)(uint32_t)perform_action((unsigned)(uintptr_t)error);
        } else {
            NSError *failure = nil;
            BOOL committed = adapted_copy ? (type & 1) != 0 : type == 2;
            result = copy_key(committed, &failure);
            if (adapted_copy) {
                if (error) *(BOOL *)error = YES;
                if (!result) saved_error = failure;
            } else if (!result && error) {
                *error = (__bridge_retained CFErrorRef)failure;
            }
            if (!result) NSLog(@"RefractUIK: read failed %@ (%ld)", failure.domain, (long)failure.code);
        }
        pthread_mutex_unlock(&key_lock);
    }
    // copy_uik and SecKeyCopySystemKey both hand the caller a +1 key.
    if (adapted_copy && !result && legacy_error) *legacy_error = saved_error;
    return result;
}

__attribute__((used, section("__DATA,__interpose")))
static const struct { const void *replacement; const void *original; } interpose = {
    (const void *)refract_copy_system_key, (const void *)SecKeyCopySystemKey
};
