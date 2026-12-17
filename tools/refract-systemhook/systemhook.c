/* refract-systemhook：refract 原生最小 tweak 注入器（搬 palera1n systemhook 的核心逻辑）。
 *
 * 由 /sbin/launchd 的 LC_LOAD_WEAK_DYLIB 载入（在 System 卷，launchd 加载时即可用，
 * 不依赖 Data/ /var/jb 已挂载）。靠 DYLD_INTERPOSE 钩 posix_spawn/posix_spawnp，给每个
 * 子进程环境追加 DYLD_INSERT_LIBRARIES=本库，于是注入沿进程树传播（launchd → 所有子进程）。
 * 平台二进制也认 DYLD_INSERT：设备 boot-args 带 amfi_get_out_of_my_way=1。
 *
 * tweak 本体在 /var/jb（Data 卷），等它挂上后按进程懒加载：扫 TweakInject 下的 dylib，
 * 读同名 .plist 的 Filter（Bundles / Executables）决定是否 dlopen。tweak 自己的依赖
 * （libellekit / CydiaSubstrate）也在 /var/jb/usr/lib，由各 tweak 的加载解析。
 *
 * 安全模式：boot-args 带 refract_safe=1 时，本库完全惰性——不注入、不加载 tweak，
 * 仅把 posix_spawn 原样转发。launchd 用弱加载 + 此惰性路径，保证 refract.py boot
 * --safe-mode 能进系统卸掉有问题的 tweak。
 */
#include <dlfcn.h>
#include <spawn.h>
#include <string.h>
#include <stdlib.h>
#include <stdio.h>
#include <stdbool.h>
#include <unistd.h>
#include <dirent.h>
#include <sys/sysctl.h>
#include <mach-o/dyld.h>
#include <CoreFoundation/CoreFoundation.h>

#define SELF_PATH "/usr/lib/refract-systemhook.dylib"   /* System 卷；注入给子进程用这个路径 */
#ifndef JB_PREFIX
#define JB_PREFIX "/var/jb"                          /* rootless；rootful 构建时 -DJB_PREFIX="" */
#endif
#define TWEAK_DIR JB_PREFIX "/usr/lib/TweakInject"
#define INSERT_KEY "DYLD_INSERT_LIBRARIES"

#define DYLD_INTERPOSE(_replacement, _replacee) \
    __attribute__((used)) static struct { const void *replacement; const void *replacee; } \
    _interpose_##_replacee __attribute__((section("__DATA,__interpose"))) = \
    { (const void *)(unsigned long)&_replacement, (const void *)(unsigned long)&_replacee };

static bool g_safe_mode = false;

static bool boot_arg_present(const char *token)
{
    char buf[1024];
    size_t len = sizeof(buf) - 1;
    if (sysctlbyname("kern.bootargs", buf, &len, NULL, 0) != 0)
        return false;
    buf[len] = '\0';
    size_t tlen = strlen(token);
    for (char *at = strstr(buf, token); at; at = strstr(at + 1, token))
        if ((at == buf || at[-1] == ' ') && (at[tlen] == '\0' || at[tlen] == ' '))
            return true;
    return false;
}

/* 这些进程不注入：注入它们会在早启动阶段造成环或破坏（与 palera1n 的排除清单同理）。 */
static bool path_blacklisted(const char *path)
{
    static const char *const deny[] = {
        "/usr/libexec/xpcproxy",          /* 由它 exec 出目标，交给目标自身那次注入 */
        "/System/Library/Frameworks/GSS.framework",
        "/usr/libexec/logd",
        "/usr/sbin/cfprefsd",
        "/usr/libexec/keybagd",
        "/usr/libexec/sandboxd",
        "/usr/libexec/init_data_protection",   /* iOS15 加密 Data 解锁链，别碰 */
        "/usr/libexec/launchd_cache_loader",
        "/sbin/mount",
        "/sbin/launchd",                  /* 已由 LC_LOAD_WEAK_DYLIB 载入，无需再插 */
        NULL,
    };
    for (const char *const *p = deny; *p; p++)
        if (strncmp(path, *p, strlen(*p)) == 0)
            return true;
    return false;
}

/* 返回新的 envp（调用方用完 free 外层数组与我们追加/改写的那个串）。不注入时返回 NULL。 */
static char **env_with_insert(const char *path, char *const envp[])
{
    if (g_safe_mode || !path || !envp || path_blacklisted(path))
        return NULL;   /* envp==NULL：不碰，避免丢掉子进程的继承环境 */

    int count = 0;
    while (envp[count]) count++;

    const char *existing = NULL;
    for (int i = 0; i < count; i++)
        if (strncmp(envp[i], INSERT_KEY "=", sizeof(INSERT_KEY)) == 0)
            existing = envp[i] + sizeof(INSERT_KEY);

    if (existing && strstr(existing, SELF_PATH))
        return NULL;   /* 已包含本库 */

    char *insert;
    if (existing) {
        if (asprintf(&insert, INSERT_KEY "=%s:%s", SELF_PATH, existing) < 0)
            return NULL;
    } else {
        insert = strdup(INSERT_KEY "=" SELF_PATH);
        if (!insert) return NULL;
    }

    char **out = malloc((size_t)(count + 2) * sizeof(char *));
    if (!out) { free(insert); return NULL; }

    int n = 0;
    bool replaced = false;
    for (int i = 0; i < count; i++) {
        if (strncmp(envp[i], INSERT_KEY "=", sizeof(INSERT_KEY)) == 0) {
            out[n++] = insert;
            replaced = true;
        } else {
            out[n++] = envp[i];
        }
    }
    if (!replaced)
        out[n++] = insert;
    out[n] = NULL;
    return out;
}

static int hook_posix_spawn(pid_t *restrict pid, const char *restrict path,
                            const posix_spawn_file_actions_t *restrict fa,
                            const posix_spawnattr_t *restrict attr,
                            char *const argv[restrict], char *const envp[restrict])
{
    char **patched = env_with_insert(path, envp);
    int r = posix_spawn(pid, path, fa, attr, argv, patched ? patched : envp);
    if (patched) {
        /* 我们只新增/改写了 INSERT 那一串；找出来 free，再 free 外层数组。 */
        for (int i = 0; patched[i]; i++) {
            bool original = false;
            for (int j = 0; envp && envp[j]; j++) if (patched[i] == envp[j]) { original = true; break; }
            if (!original) { free(patched[i]); break; }
        }
        free(patched);
    }
    return r;
}

static int hook_posix_spawnp(pid_t *restrict pid, const char *restrict file,
                             const posix_spawn_file_actions_t *restrict fa,
                             const posix_spawnattr_t *restrict attr,
                             char *const argv[restrict], char *const envp[restrict])
{
    char **patched = env_with_insert(file, envp);
    int r = posix_spawnp(pid, file, fa, attr, argv, patched ? patched : envp);
    if (patched) {
        for (int i = 0; patched[i]; i++) {
            bool original = false;
            for (int j = 0; envp && envp[j]; j++) if (patched[i] == envp[j]) { original = true; break; }
            if (!original) { free(patched[i]); break; }
        }
        free(patched);
    }
    return r;
}

DYLD_INTERPOSE(hook_posix_spawn, posix_spawn)
DYLD_INTERPOSE(hook_posix_spawnp, posix_spawnp)

/* 当前进程是否命中某 tweak 的 Filter。极简：只看 Bundles（CFBundleIdentifier）与
 * Executables（可执行名）。无 plist 或解析失败 → 不加载（保守）。 */
static bool tweak_matches(CFDictionaryRef filter)
{
    if (!filter) return false;

    CFArrayRef execs = CFDictionaryGetValue(filter, CFSTR("Executables"));
    if (execs && CFGetTypeID(execs) == CFArrayGetTypeID()) {
        char self[1024]; uint32_t sz = sizeof(self);
        if (_NSGetExecutablePath(self, &sz) == 0) {
            const char *base = strrchr(self, '/'); base = base ? base + 1 : self;
            CFStringRef want = CFStringCreateWithCString(NULL, base, kCFStringEncodingUTF8);
            for (CFIndex i = 0, n = CFArrayGetCount(execs); i < n; i++)
                if (CFEqual(CFArrayGetValueAtIndex(execs, i), want)) { CFRelease(want); return true; }
            CFRelease(want);
        }
    }

    CFArrayRef bundles = CFDictionaryGetValue(filter, CFSTR("Bundles"));
    if (bundles && CFGetTypeID(bundles) == CFArrayGetTypeID()) {
        CFBundleRef main = CFBundleGetMainBundle();
        CFStringRef id = main ? CFBundleGetIdentifier(main) : NULL;
        if (id)
            for (CFIndex i = 0, n = CFArrayGetCount(bundles); i < n; i++)
                if (CFEqual(CFArrayGetValueAtIndex(bundles, i), id)) return true;
    }
    return false;
}

static CFDictionaryRef read_plist(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    if (n <= 0) { fclose(f); return NULL; }
    void *buf = malloc((size_t)n);
    if (!buf || fread(buf, 1, (size_t)n, f) != (size_t)n) { free(buf); fclose(f); return NULL; }
    fclose(f);
    CFDataRef data = CFDataCreateWithBytesNoCopy(NULL, buf, n, kCFAllocatorNull);
    CFDictionaryRef plist = NULL;
    if (data) {
        CFPropertyListRef p = CFPropertyListCreateWithData(NULL, data, kCFPropertyListImmutable, NULL, NULL);
        if (p) {
            if (CFGetTypeID(p) == CFDictionaryGetTypeID()) plist = p; else CFRelease(p);
        }
        CFRelease(data);
    }
    free(buf);
    return plist;
}

static void load_tweaks(void)
{
    DIR *dir = opendir(TWEAK_DIR);
    if (!dir) return;   /* Data 未挂载或没装 tweak */
    struct dirent *e;
    while ((e = readdir(dir))) {
        size_t len = strlen(e->d_name);
        if (len < 7 || strcmp(e->d_name + len - 6, ".dylib") != 0) continue;
        char plist[1200], dylib[1200];
        snprintf(dylib, sizeof(dylib), TWEAK_DIR "/%s", e->d_name);
        snprintf(plist, sizeof(plist), TWEAK_DIR "/%.*s.plist", (int)(len - 6), e->d_name);
        CFDictionaryRef root = read_plist(plist);
        CFDictionaryRef filter = root ? CFDictionaryGetValue(root, CFSTR("Filter")) : NULL;
        bool match = tweak_matches(filter);
        if (root) CFRelease(root);
        if (match) dlopen(dylib, RTLD_LAZY | RTLD_GLOBAL);
    }
    closedir(dir);
}

__attribute__((constructor))
static void refract_systemhook_init(void)
{
    g_safe_mode = boot_arg_present("refract_safe=1");
    if (g_safe_mode) return;             /* 安全模式：仅保留原样转发的 posix_spawn */
    if (getpid() == 1) return;           /* launchd 本身不加载 tweak，只做传播 */
    load_tweaks();
}
