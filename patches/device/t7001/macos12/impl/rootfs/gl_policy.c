/* OpenGL 按进程选 GPU 还是软件渲染（白名单 / 黑名单）。
 *
 * libGFXShared 枚举加速器、读不到 IOGLBundleName 时，gl_renderer.py 的跳板 dlopen 本库、调 refract_gl_renderer()：
 * 返回 "AppleMetalOpenGLRenderer"（+1 引用，与 IORegistryEntryCreateCFProperty 一样，调用方照常 CFRelease）就走 GPU；
 * 返回 NULL（或本库加载失败）就与不打 gl_renderer 时完全一样，跳过这块显卡，OpenGL 用软件渲染。
 *
 * 为什么要分进程：GL-on-Metal 曾在 Photo Booth 里让 A8X 的 GPU 卡死（多重采样附件的存储动作定得太晚，agx_shim.c 已处理），
 * 别的程序也可能撞上没见过的问题。默认白名单：只有核对过的程序走 GPU，其余照旧软件渲染。
 *
 * 判断顺序（先命中先生效）：
 *   1. 环境变量 REFRACT_GL=gpu / cpu（从终端启动单个程序时试用）
 *   2. 名单文件 LIST_FILE 的 CPU 数组、GPU 数组（用户自己加的）
 *   3. 内置的 BUILTIN_CPU、BUILTIN_GPU，屏幕保护程序宿主另按加载的屏保判断（system_gl_saver）
 *   4. 名单文件的 Mode：blacklist → GPU；其余（默认 whitelist）→ 软件渲染
 * 名单项与进程的 bundle ID 或进程名（getprogname）完全相等即命中，区分大小写。
 * 名单文件不用 CFPreferences：App 沙盒（application.sb）放行 /Library，但挡 /Library/Preferences，cfprefsd 也按域拦；
 * 直接读 /Library/Application Support 下的 plist，沙盒程序也能读（规则取自新版系统的 application.sb，12.6 未上机核对）。
 * 文件不存在或读不了时按内置名单和默认模式走，读不了会记日志。
 * 每个进程只判断一次，改了名单要重开程序。判断结果打一行系统日志（子系统 com.refract.gl）。
 */
#include <CoreFoundation/CoreFoundation.h>
#include <errno.h>
#include <fcntl.h>
#include <mach-o/dyld.h>
#include <os/log.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>

#define RENDERER "AppleMetalOpenGLRenderer"
#define LIST_FILE "/Library/Application Support/refract/OpenGL.plist"

/* 内置白名单。Photo Booth 上机验证过；国际象棋、Grapher 按 12.6 的二进制静态核对过：没有 alpha test、用户裁剪面、多边形线框和
 * glPointSize，用到的线宽、折线、模板在 A8X 上单独试过能画，两个程序本身还没有上机验证。怀疑画错或卡死时加进用户 CPU 名单即可退回。
 * 不列的：ColorSync 实用工具用 glPointSize 和多边形线框，上机试过，GPU 上点大小是乱的、线框不显示；
 * 音乐的可视化效果默认用 Metal（use-metal-for-visualizers），不经过这里；屏幕保护程序见 system_gl_saver()。 */
static const char *const BUILTIN_GPU[] = {
    "com.apple.PhotoBooth",
    "com.apple.Chess",
    "com.apple.grapher",
};

/* 屏幕保护程序的宿主（全屏和系统偏好设置里的预览都是它）。系统自带的里只有 Flurry 用 OpenGL：它开着 alpha test，但条件是
 * alpha > 0、又总按源 alpha 混合，被丢掉的像素本来就不影响画面。Arabesque、Shell 有 Metal 设备就用 Metal，不经过这里。
 * 第三方屏保装在 SAVER_DIR 以外，也由同一个宿主加载，没核对过，不能跟着走 GPU，所以按已加载的映像判断。 */
#define SAVER_HOST "com.apple.ScreenSaver.Engine.legacyScreenSaver"
#define SAVER_DIR "/System/Library/Screen Savers/"
#define SAVER_GL SAVER_DIR "Flurry.saver/"

/* 内置黑名单：只在 Mode=blacklist 时有意义（白名单模式下不在 GPU 名单里的本来就走软件渲染）。
 * QuickTime Player 观察到过录像失败，但留存的日志里没有 GPU 错误，要重测；
 * FaceTime 走同一条摄像头路径，未实测，按推测一并排除。 */
static const char *const BUILTIN_CPU[] = {
    "com.apple.QuickTimePlayerX",
    "com.apple.FaceTime",
};

static int use_gpu;
static pthread_once_t once = PTHREAD_ONCE_INIT;

static int matches(const char *entry, const char *bundle, const char *name)
{
    return (bundle && strcmp(entry, bundle) == 0) || (name && strcmp(entry, name) == 0);
}

static int in_builtin(const char *const *list, size_t count, const char *bundle, const char *name)
{
    for (size_t i = 0; i < count; i++)
        if (matches(list[i], bundle, name))
            return 1;
    return 0;
}

/* 读名单文件；不存在、读不了或不是字典都返回 NULL */
static CFDictionaryRef copy_list(void)
{
    static UInt8 data[65536];                            /* 只在 pthread_once 里用 */
    CFPropertyListRef plist = NULL;
    size_t used = 0;
    ssize_t n;
    int fd = open(LIST_FILE, O_RDONLY | O_CLOEXEC | O_NONBLOCK);

    if (fd < 0) {
        if (errno != ENOENT)
            os_log_error(os_log_create("com.refract.gl", "policy"), "读不了名单 " LIST_FILE "：%{public}s", strerror(errno));
        return NULL;
    }
    while (used < sizeof data && (n = read(fd, data + used, sizeof data - used)) > 0)
        used += (size_t)n;
    close(fd);
    CFDataRef raw = used ? CFDataCreate(NULL, data, (CFIndex)used) : NULL;
    if (raw) {
        plist = CFPropertyListCreateWithData(NULL, raw, kCFPropertyListImmutable, NULL, NULL);
        CFRelease(raw);
    }
    if (plist && CFGetTypeID(plist) == CFDictionaryGetTypeID())
        return plist;
    os_log_error(os_log_create("com.refract.gl", "policy"), "名单 " LIST_FILE " 不是有效的 plist 字典，忽略");
    if (plist)
        CFRelease(plist);
    return NULL;
}

static int in_list(CFDictionaryRef file, CFStringRef key, const char *bundle, const char *name)
{
    CFPropertyListRef value = file ? CFDictionaryGetValue(file, key) : NULL;       /* Get：不持有 */
    int hit = 0;
    if (value && CFGetTypeID(value) == CFArrayGetTypeID()) {
        CFArrayRef list = value;
        for (CFIndex i = 0, n = CFArrayGetCount(list); i < n && !hit; i++) {
            CFStringRef item = CFArrayGetValueAtIndex(list, i);
            char buf[512];
            if (CFGetTypeID(item) == CFStringGetTypeID() && CFStringGetCString(item, buf, sizeof buf, kCFStringEncodingUTF8))
                hit = matches(buf, bundle, name);
        }
    }
    return hit;
}

static int blacklist_mode(CFDictionaryRef file)
{
    CFPropertyListRef value = file ? CFDictionaryGetValue(file, CFSTR("Mode")) : NULL;
    return value && CFGetTypeID(value) == CFStringGetTypeID() &&
           CFStringCompare(value, CFSTR("blacklist"), kCFCompareCaseInsensitive) == kCFCompareEqualTo;
}

/* 宿主里加载的屏保是否只有系统自带、核对过的 OpenGL 屏保。每个进程只判断一次，宿主又能在一个进程里先后加载
 * 几个屏保：放过 Flurry 之后再在同一进程里加载第三方屏保，它也会走 GPU。要避免就把 SAVER_HOST 加进用户 CPU 名单。 */
static int system_gl_saver(void)
{
    int found = 0;
    for (uint32_t i = 0; i < _dyld_image_count(); i++) {
        const char *path = _dyld_get_image_name(i);
        if (!path || !strstr(path, ".saver/"))
            continue;
        if (strncmp(path, SAVER_DIR, strlen(SAVER_DIR)) != 0)
            return 0;
        found |= strncmp(path, SAVER_GL, strlen(SAVER_GL)) == 0;
    }
    return found;
}

static void decide(void)
{
    char bundle[512] = "";
    CFBundleRef main = CFBundleGetMainBundle();
    CFStringRef ident = main ? CFBundleGetIdentifier(main) : NULL;          /* Get：不持有 */
    if (ident && !CFStringGetCString(ident, bundle, sizeof bundle, kCFStringEncodingUTF8))
        bundle[0] = 0;
    const char *id = bundle[0] ? bundle : NULL;
    const char *name = getprogname();
    const char *why;
    CFDictionaryRef file = copy_list();

    const char *env = getenv("REFRACT_GL");
    if (env && strcasecmp(env, "gpu") == 0)
        use_gpu = 1, why = "环境变量 REFRACT_GL";
    else if (env && strcasecmp(env, "cpu") == 0)
        use_gpu = 0, why = "环境变量 REFRACT_GL";
    else if (in_list(file, CFSTR("CPU"), id, name))
        use_gpu = 0, why = "用户 CPU 名单";
    else if (in_list(file, CFSTR("GPU"), id, name))
        use_gpu = 1, why = "用户 GPU 名单";
    else if (in_builtin(BUILTIN_CPU, sizeof BUILTIN_CPU / sizeof *BUILTIN_CPU, id, name))
        use_gpu = 0, why = "内置 CPU 名单";
    else if (in_builtin(BUILTIN_GPU, sizeof BUILTIN_GPU / sizeof *BUILTIN_GPU, id, name))
        use_gpu = 1, why = "内置 GPU 名单";
    else if (id && strcmp(id, SAVER_HOST) == 0 && system_gl_saver())
        use_gpu = 1, why = "系统自带的 OpenGL 屏保";
    else if (blacklist_mode(file))
        use_gpu = 1, why = "黑名单模式默认";
    else
        use_gpu = 0, why = "白名单模式默认";

    os_log(os_log_create("com.refract.gl", "policy"), "refract-gl: %{public}s (%{public}s) → %{public}s（%{public}s）",
           id ? id : "-", name ? name : "-", use_gpu ? "GPU" : "软件渲染", why);
    if (file)
        CFRelease(file);
}

__attribute__((visibility("default"))) CFStringRef refract_gl_renderer(void)
{
    pthread_once(&once, decide);
    return use_gpu ? CFStringCreateWithCString(kCFAllocatorDefault, RENDERER, kCFStringEncodingUTF8) : NULL;
}
