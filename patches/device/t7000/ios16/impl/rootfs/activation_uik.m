// N56 的 12 SEP 没有系统 UIK（sel 43 失败）：UIK 改用 14 式 SEA 引用密钥，引用存在系统组容器里。
// 16 的 mobileactivationd 经 __got 调 SecKeyCopySystemKey；构造函数把主程序 __got 里这一槽换成本函数
// （不依赖 dyld 是否放行 __interpose）。type 2/3 = 已提交/待提交 UIK；type -2 = bump/commit（action 在 x1）。
#import <Foundation/Foundation.h>
#import <Security/Security.h>
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <sys/mman.h>
#include <pthread.h>
#include <errno.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdio.h>

extern const CFStringRef kSecAttrTokenIDAppleKeyStore;
extern const CFStringRef kSecAttrTokenOID;
extern const CFStringRef kSecAttrKeyTypeSecureEnclaveAttestation;
extern const CFStringRef kSecAttrAccessibleAlwaysThisDeviceOnlyPrivate;
extern SecKeyRef SecKeyCopySystemKey(uint32_t, CFErrorRef *);
extern char *container_system_group_path_for_identifier(void *, const char *, int *);

static const uint32_t uik_action = UINT32_MAX - 1;
static pthread_mutex_t key_lock = PTHREAD_MUTEX_INITIALIZER;

static NSError *key_error(CFErrorRef error) {
    return error ? CFBridgingRelease(error) :
        [NSError errorWithDomain:NSOSStatusErrorDomain code:errSecInternalComponent userInfo:nil];
}

static NSURL *key_directory(NSError **error) {
    int code = 0;
    char *path = container_system_group_path_for_identifier(
        NULL, "systemgroup.com.apple.mobileactivationd", &code);
    if (!path) {
        if (error) *error = [NSError errorWithDomain:NSPOSIXErrorDomain code:code userInfo:nil];
        return nil;
    }
    NSURL *directory = [[NSURL fileURLWithPath:@(path) isDirectory:YES]
        URLByAppendingPathComponent:@"Library/uik" isDirectory:YES];
    free(path);
    if (![[NSFileManager defaultManager] createDirectoryAtURL:directory
            withIntermediateDirectories:YES
            attributes:@{NSFileProtectionKey: NSFileProtectionNone} error:error]) return nil;
    return directory;
}

static NSMutableDictionary *key_parameters(CFErrorRef *error) {
    SecAccessControlRef access = SecAccessControlCreateWithFlags(
        NULL, kSecAttrAccessibleAlwaysThisDeviceOnlyPrivate, kSecAccessControlPrivateKeyUsage, error);
    if (!access) return nil;
    return [@{
        (__bridge id)kSecAttrIsPermanent: @NO,
        (__bridge id)kSecAttrTokenID: (__bridge id)kSecAttrTokenIDAppleKeyStore,
        (__bridge id)kSecAttrAccessControl: CFBridgingRelease(access)
    } mutableCopy];
}

static SecKeyRef read_key(NSURL *file, NSError **error) {
    NSData *reference = [NSData dataWithContentsOfURL:file options:0 error:error];
    if (!reference) return NULL;
    CFErrorRef failure = NULL;
    NSMutableDictionary *parameters = key_parameters(&failure);
    if (!parameters) {
        if (error) *error = key_error(failure);
        else if (failure) CFRelease(failure);
        return NULL;
    }
    parameters[(__bridge id)kSecAttrTokenOID] = reference;
    SecKeyRef key = SecKeyCreateWithData((__bridge CFDataRef)[NSData data],
        (__bridge CFDictionaryRef)parameters, &failure);
    if (!key) {
        if (error) *error = key_error(failure);
        else if (failure) CFRelease(failure);
    }
    return key;
}

static SecKeyRef generate_key(NSURL *file, NSError **error) {
    CFErrorRef failure = NULL;
    NSMutableDictionary *parameters = key_parameters(&failure);
    if (!parameters) {
        if (error) *error = key_error(failure);
        else if (failure) CFRelease(failure);
        return NULL;
    }
    parameters[(__bridge id)kSecAttrKeyType] = (__bridge id)kSecAttrKeyTypeSecureEnclaveAttestation;
    SecKeyRef key = SecKeyCreateRandomKey((__bridge CFDictionaryRef)parameters, &failure);
    if (!key) {
        if (error) *error = key_error(failure);
        else if (failure) CFRelease(failure);
        return NULL;
    }
    NSDictionary *attributes = CFBridgingRelease(SecKeyCopyAttributes(key));
    NSData *reference = attributes[(__bridge id)kSecAttrTokenOID];
    if (![reference isKindOfClass:[NSData class]] ||
        ![reference writeToURL:file options:NSDataWritingAtomic | NSDataWritingFileProtectionNone error:error]) {
        if (!reference && error) *error = key_error(NULL);
        CFRelease(key);
        return NULL;
    }
    NSLog(@"RefractUIK: generated legacy SEA reference");
    return key;
}

static SecKeyRef copy_key(BOOL committed, NSError **error) {
    NSURL *directory = key_directory(error);
    if (!directory) return NULL;
    NSURL *pending = [directory URLByAppendingPathComponent:@"refract-pending.key"];
    NSURL *current = [directory URLByAppendingPathComponent:@"refract-committed.key"];
    NSFileManager *files = [NSFileManager defaultManager];
    NSURL *wanted = committed ? current : pending;
    if ([files fileExistsAtPath:wanted.path]) return read_key(wanted, error);
    NSURL *other = committed ? pending : current;
    if ([files fileExistsAtPath:other.path]) return read_key(other, error);
    return generate_key(pending, error);
}

static int perform_action(unsigned action) {
    NSError *error = nil;
    NSURL *directory = key_directory(&error);
    BOOL success = NO;
    if (directory) {
        NSURL *pending = [directory URLByAppendingPathComponent:@"refract-pending.key"];
        NSURL *current = [directory URLByAppendingPathComponent:@"refract-committed.key"];
        if (action == 1) {
            SecKeyRef key = generate_key(pending, &error);
            success = key != NULL;
            if (key) CFRelease(key);
        } else if (action == 2) {
            if ([[NSFileManager defaultManager] fileExistsAtPath:pending.path]) {
                success = rename(pending.fileSystemRepresentation, current.fileSystemRepresentation) == 0;
                if (!success) error = [NSError errorWithDomain:NSPOSIXErrorDomain code:errno userInfo:nil];
            } else {
                success = [[NSFileManager defaultManager] fileExistsAtPath:current.path];
            }
            if (success) NSLog(@"RefractUIK: committed legacy SEA reference");
        }
    }
    if (!success) NSLog(@"RefractUIK: action %u failed %@ (%ld)", action, error.domain, (long)error.code);
    return success ? 0 : (int)0xe00002c2;
}

// SecKeyCopySystemKey 的替身：UIK 两种类型和 bump/commit 走 SEA 引用密钥，其余类型（SIK、DAK…）照旧。
static SecKeyRef refract_copy_system_key(uint32_t type, CFErrorRef *error) {
    if (type != uik_action && type != 2 && type != 3)
        return SecKeyCopySystemKey(type, error);
    SecKeyRef result;
    @autoreleasepool {
        pthread_mutex_lock(&key_lock);
        if (type == uik_action) {
            result = (SecKeyRef)(uintptr_t)(uint32_t)perform_action((unsigned)(uintptr_t)error);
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
