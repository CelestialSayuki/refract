/* 打开 SpringBoard 的 SBShowNonDefaultSystemApps（默认不显示 Cydia / Loader 这类非出厂系统应用）。
 * 以 mobile 身份走 CFPreferences，不用杀 cfprefsd、改文件；原来没开时结束 SpringBoard，让它重读。
 * 不用 binpack 的 killall：它取进程列表时会一直重试，占满一个核，后面的 SSH 也起不来（13、14 都见过）。 */
#include <dlfcn.h>
#include <string.h>

typedef const void *Ref;
int setuid(unsigned), setenv(const char *, const char *, int), kill(int, int);   /* 仓库内最小 SDK 没有这些头文件 */
int proc_listallpids(void *, int), proc_name(int, void *, unsigned);

int main(void)
{
    static int pids[4096];
    char name[64];
    if (setuid(501) || setenv("HOME", "/var/mobile", 1)) return 2;
    void *cf = dlopen("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", RTLD_NOW);
    if (!cf) return 3;
    Ref (*string)(Ref, const char *, unsigned) = dlsym(cf, "CFStringCreateWithCString");
    unsigned char (*get)(Ref, Ref, unsigned char *) = dlsym(cf, "CFPreferencesGetAppBooleanValue");
    void (*set)(Ref, Ref, Ref) = dlsym(cf, "CFPreferencesSetAppValue");
    unsigned char (*sync)(Ref) = dlsym(cf, "CFPreferencesAppSynchronize");
    Ref *yes = dlsym(cf, "kCFBooleanTrue");
    if (!string || !get || !set || !sync || !yes) return 4;
    Ref key = string(0, "SBShowNonDefaultSystemApps", 0x08000100), app = string(0, "com.apple.springboard", 0x08000100);
    if (get(key, app, 0)) return 0;
    set(key, *yes, app);
    if (!sync(app)) return 5;
    int count = proc_listallpids(pids, sizeof(pids));
    for (int i = 0; i < count; i++)
        if (proc_name(pids[i], name, sizeof(name)) > 0 && !strcmp(name, "SpringBoard")) kill(pids[i], 15);
    return 0;
}
