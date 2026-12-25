// 苹果扬声器保护插件（aufx spp3）的离线试算：给它正弦，只看输出数值。不打开音频设备，不出声；除日志文件外不写任何东西。
//   spp3_check [-n] [-p 插件] [-l 日志] <J81 参数 plist>
//     -n  不判耗时（在 Mac 上核对对照表时用）
// 退出码：0 通过，1 不通过，2 用法或环境不对（没有开始试算），3 崩溃或超时。
//
// 插件不经组件注册表：直接调它导出的工厂函数，用返回的方法表（所以不碰 coreaudiod，也不受系统里注册的同名组件影响）。
// 对照表 REF 是在 Apple Silicon Mac 上用同一份插件、同一份参数跑出来的；参数文件是 Apple 的，不入库，由 fetch_params.py 从用户自己的
// IPSW 取。做法和结论见 docs/j81/macos12.md"扬声器"。
#include <AudioToolbox/AudioToolbox.h>
#include <CommonCrypto/CommonDigest.h>
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <mach/mach_time.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/sysctl.h>
#include <sys/ucontext.h>
#include <unistd.h>

#define FS 48000.0
#define FRAMES 512
#define BUDGET_MS (FRAMES / FS * 1e3)          // 一块音频的时长，10.67 ms
#define SETTLE 3.0                              // 每点渲染的秒数，取最后 1 秒
#define TIMEOUT 300                             // 整个程序的时限，秒

enum { kPlist = 64003, kClosedLoop = 64004 };   // 插件自己的属性
enum { kThermalGain = 12, kDisplacementGain = 13, kOLTemperature = 8 };

static const char *PLUGIN = "/System/Library/Components/AudioDSP.component/Contents/MacOS/AudioDSP";
static const char *PARAMS_SHA256 = "8660eea8393268b1b95e873d9c923f0e418c4ef1e573f432e17ea7912126821b";

static int failures;
static uint64_t ticks_per_ms;
static uintptr_t image_base;

static void check(int ok, const char *what) {
    printf("  %s  %s\n", ok ? "通过  " : "不通过", what);
    failures += !ok;
    fflush(stdout);
}

static void usage(const char *why) {
    fprintf(stdout, "没有开始试算：%s\n用法：spp3_check [-n] [-p 插件] [-l 日志] <J81 参数 plist>\n", why);
    exit(2);
}

// ---------------------------------------------------------------- 崩溃与超时
static void on_crash(int sig, siginfo_t *info, void *context) {
    const ucontext_t *uc = context;
    uintptr_t pc = (uintptr_t)uc->uc_mcontext->__ss.__pc;
    char line[256];
    uint32_t insn = sig == SIGILL ? *(const uint32_t *)pc : 0;
    int n = snprintf(line, sizeof line, "\n不通过：信号 %d，pc %#lx（插件内偏移 %#lx），指令 %08x，地址 %p\n", sig, pc, pc - image_base, insn, info->si_addr);
    write(STDOUT_FILENO, line, (size_t)n);
    _exit(3);
}

static void on_timeout(int sig) {
    (void)sig;
    static const char text[] = "\n不通过：超过时限，已自动停止\n";
    write(STDOUT_FILENO, text, sizeof text - 1);
    _exit(3);
}

// ---------------------------------------------------------------- 插件
typedef AudioComponentPlugInInterface Unit;
typedef Unit *(*Factory)(const AudioComponentDescription *);
static Factory factory;

#define METHOD(unit, selector, type) ((type)(void *)(unit)->Lookup(selector))
typedef OSStatus (*SetProperty)(void *, AudioUnitPropertyID, AudioUnitScope, AudioUnitElement, const void *, UInt32);
typedef OSStatus (*GetParameter)(void *, AudioUnitParameterID, AudioUnitScope, AudioUnitElement, Float32 *);
typedef OSStatus (*Initialize)(void *);
typedef OSStatus (*Render)(void *, AudioUnitRenderActionFlags *, const AudioTimeStamp *, UInt32, UInt32, AudioBufferList *);

typedef struct { double freq, gain, phase; } Tone;          // freq < 0：白噪声

static OSStatus feed(void *ref, AudioUnitRenderActionFlags *flags, const AudioTimeStamp *when, UInt32 bus, UInt32 frames, AudioBufferList *list) {
    (void)flags; (void)when; (void)bus;
    Tone *tone = ref;
    static uint32_t seed = 1;
    for (UInt32 i = 0; i < frames; i++) {
        double v;
        if (tone->freq < 0) {
            seed = seed * 1664525u + 1013904223u;
            v = tone->gain * ((int32_t)seed / 2147483648.0);
        } else {
            v = tone->gain * sin(tone->phase);
            tone->phase = fmod(tone->phase + 2 * M_PI * tone->freq / FS, 2 * M_PI);
        }
        for (UInt32 c = 0; c < list->mNumberBuffers; c++) ((float *)list->mBuffers[c].mData)[i] = (float)v;
    }
    return noErr;
}

static OSStatus set(Unit *u, AudioUnitPropertyID id, AudioUnitScope scope, const void *data, UInt32 size) {
    return METHOD(u, kAudioUnitSetPropertySelect, SetProperty)(u, id, scope, 0, data, size);
}

static float parameter(Unit *u, AudioUnitParameterID id, AudioUnitScope scope) {
    Float32 v = NAN;
    METHOD(u, kAudioUnitGetParameterSelect, GetParameter)(u, id, scope, 0, &v);
    return v;
}

// 开环、不接回采（输入 1 留空），和准备接进系统的接法相同
static Unit *make(CFDictionaryRef params, Tone *tone, int bypass) {
    AudioComponentDescription desc = {'aufx', 'spp3', 'appl', 0, 0};
    Unit *u = factory(&desc);
    if (!u || u->Open(u, (AudioComponentInstance)u)) return NULL;
    AudioStreamBasicDescription f = {FS, kAudioFormatLinearPCM, kAudioFormatFlagsNativeFloatPacked | kAudioFormatFlagIsNonInterleaved, 4, 1, 4, 2, 32, 0};
    UInt32 frames = FRAMES, off = 0, on = 1;
    AURenderCallbackStruct callback = {feed, tone};
    OSStatus e = set(u, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Input, &f, sizeof f);
    e = e ?: set(u, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Output, &f, sizeof f);
    e = e ?: set(u, kAudioUnitProperty_MaximumFramesPerSlice, kAudioUnitScope_Global, &frames, sizeof frames);
    e = e ?: set(u, kClosedLoop, kAudioUnitScope_Global, &off, sizeof off);
    e = e ?: set(u, kAudioUnitProperty_SetRenderCallback, kAudioUnitScope_Input, &callback, sizeof callback);
    if (params) set(u, kPlist, kAudioUnitScope_Global, &params, sizeof params);     // 坏参数的返回值不看，看它之后怎么渲染
    if (bypass) e = e ?: set(u, kAudioUnitProperty_BypassEffect, kAudioUnitScope_Global, &on, sizeof on);
    e = e ?: METHOD(u, kAudioUnitInitializeSelect, Initialize)(u);
    if (e) { u->Close(u); return NULL; }
    return u;
}

typedef struct { double rms, peak; int bad; } Level;

static Level render(Unit *u, double seconds, float *wall) {
    static float out[2][FRAMES];
    static double position;
    struct { UInt32 n; AudioBuffer b[2]; } list;
    long blocks = (long)(seconds * FS / FRAMES), tail = blocks - (long)(FS / FRAMES), count = 0;
    double sum = 0;
    Level level = {0, 0, 0};
    Render run = METHOD(u, kAudioUnitRenderSelect, Render);
    for (long i = 0; i < blocks; i++) {
        list.n = 2;
        for (int c = 0; c < 2; c++) list.b[c] = (AudioBuffer){1, sizeof out[c], out[c]};
        AudioTimeStamp when = {.mSampleTime = position, .mFlags = kAudioTimeStampSampleTimeValid};
        AudioUnitRenderActionFlags flags = 0;
        position += FRAMES;
        uint64_t t = mach_absolute_time();
        OSStatus e = run(u, &flags, &when, 0, FRAMES, (AudioBufferList *)&list);
        if (wall) wall[i] = (float)((double)(mach_absolute_time() - t) / (double)ticks_per_ms);
        if (e) { level.bad = 1; return level; }
        for (int c = 0; c < 2; c++) {
            const float *p = list.b[c].mData;
            for (int k = 0; k < FRAMES; k++) {
                double v = fabs((double)p[k]);
                if (!(v < 1e6)) level.bad = 1;
                if (i < tail) continue;
                if (v > level.peak) level.peak = v;
                sum += v * v;
                count++;
            }
        }
    }
    level.rms = sqrt(sum / (double)count);
    return level;
}

// 输出相对输入的 dB；做不出来或输出不是数时返回 NAN
static double gain_at(CFDictionaryRef params, double freq, double db, int bypass) {
    Tone tone = {freq, pow(10, db / 20), 0};
    Unit *u = make(params, &tone, bypass);
    if (!u) return NAN;
    Level level = render(u, SETTLE, NULL);
    u->Close(u);
    return level.bad ? NAN : 20 * log10(level.rms * M_SQRT2 / tone.gain);
}

// ---------------------------------------------------------------- 参数
static CFMutableDictionaryRef parse(CFDataRef data) {
    CFPropertyListRef p = CFPropertyListCreateWithData(NULL, data, kCFPropertyListMutableContainersAndLeaves, NULL, NULL);
    if (p && CFGetTypeID(p) == CFDictionaryGetTypeID()) return (CFMutableDictionaryRef)p;
    if (p) CFRelease(p);
    return NULL;
}

static CFDataRef slurp(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    static UInt8 buffer[65536];
    size_t n = fread(buffer, 1, sizeof buffer, f);
    fclose(f);
    return CFDataCreate(NULL, buffer, (CFIndex)n);
}

static CFMutableDictionaryRef variant(CFDataRef data, CFStringRef key, double factor) {     // 两个声道的 key 都乘 factor
    CFMutableDictionaryRef d = parse(data);
    CFArrayRef channels = CFDictionaryGetValue(d, CFSTR("ChannelSpecificParams"));
    for (CFIndex i = 0; i < CFArrayGetCount(channels); i++) {
        CFMutableDictionaryRef c = (CFMutableDictionaryRef)CFArrayGetValueAtIndex(channels, i);
        double v = 0;
        CFNumberGetValue(CFDictionaryGetValue(c, key), kCFNumberDoubleType, &v);
        v *= factor;
        CFNumberRef n = CFNumberCreate(NULL, kCFNumberDoubleType, &v);
        CFDictionarySetValue(c, key, n);
        CFRelease(n);
    }
    return d;
}

// ---------------------------------------------------------------- 试算
static const double FREQ[] = {60, 100, 200, 300, 477, 800, 1500, 4000};
static const double LEVEL[] = {-40, -12, -6, -3, 0};
enum { NF = sizeof FREQ / sizeof *FREQ, NL = sizeof LEVEL / sizeof *LEVEL };
// 插件的温度状态会延续到同一进程里的下一个实例，所以对照表只对这里的顺序成立：改了 FREQ、LEVEL、SETTLE 或顺序都要重新生成。
// 与运行快慢无关（每次试算间加停顿，四位小数都不变）。
static const double REF[NL][NF] = {
    {-0.183, -0.450, -1.503, -2.681, -3.592, -2.505, -0.920, -0.136},
    {-0.177, -0.446, -1.501, -2.680, -3.592, -2.505, -0.920, -0.136},
    {-4.436, -4.416, -4.255, -3.900, -3.592, -2.505, -0.920, -0.148},
    {-7.426, -7.385, -7.111, -6.515, -4.459, -3.039, -3.085, -3.391},
    {-10.424, -10.376, -10.049, -9.327, -6.756, -7.033, -6.428, -6.636},
};
#define TOLERANCE 0.20

static void test_table(CFDictionaryRef params) {
    double worst = 0;
    printf("\n[1] 限幅曲线：输出相对输入（dB），括号里是和 Mac 对照表的差\n  输入  ");
    for (int f = 0; f < NF; f++) printf("%8.0f Hz   ", FREQ[f]);
    printf("\n");
    for (int l = 0; l < NL; l++) {
        printf("  %+4.0f dB", LEVEL[l]);
        for (int f = 0; f < NF; f++) {
            double v = gain_at(params, FREQ[f], LEVEL[l], 0), d = v - REF[l][f];
            printf(" %6.2f(%+5.2f)", v, d);
            worst = isnan(d) ? INFINITY : fmax(worst, fabs(d));
        }
        printf("\n");
        fflush(stdout);
    }
    char text[128];
    snprintf(text, sizeof text, "最大差 %.2f dB（容许 %.2f）", worst, TOLERANCE);
    check(worst <= TOLERANCE, text);
}

static int near(double v, double want, double tolerance) { return fabs(v - want) <= tolerance; }      // NAN 时为假

static void test_scaling(CFDataRef data, CFDictionaryRef params) {
    printf("\n[2] 限幅跟着参数走（100 Hz，0 dB 输入）\n");
    CFDictionaryRef loud = variant(data, CFSTR("ag"), 2), tight = variant(data, CFSTR("x_lim"), 0.5);
    double base = gain_at(params, 100, 0, 0), a = gain_at(loud, 100, 0, 0), b = gain_at(tight, 100, 0, 0);
    char text[128];
    snprintf(text, sizeof text, "ag 加倍：再压 %.2f dB（应约 6.0）", base - a);
    check(near(base - a, 6.02, 0.3), text);
    snprintf(text, sizeof text, "x_lim 减半：再压 %.2f dB（应约 6.0）", base - b);
    check(near(base - b, 6.02, 0.3), text);
    CFRelease(loud);
    CFRelease(tight);
}

static void test_failsafe(CFDataRef data, CFDictionaryRef params) {
    printf("\n[3] 参数坏了时不直通（1500 Hz，-20 dB 输入，应固定衰减 20 dB）\n");
    CFMutableDictionaryRef version = parse(data), channels = parse(data);
    int six = 6;
    CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &six);
    CFDictionarySetValue(version, CFSTR("Version"), n);
    CFRelease(n);
    CFDictionaryRemoveValue(channels, CFSTR("ChannelSpecificParams"));
    struct { const char *name; CFDictionaryRef params; } cases[] = {{"没有参数", NULL}, {"版本号不对", version}, {"缺声道参数", channels}};
    char text[128];
    for (int i = 0; i < 3; i++) {
        double v = gain_at(cases[i].params, 1500, -20, 0);
        snprintf(text, sizeof text, "%s：%.2f dB", cases[i].name, v);
        check(near(v, -20, 0.1), text);
    }
    double v = gain_at(params, 100, 0, 1);
    snprintf(text, sizeof text, "对照：主动旁路时 %.2f dB（应为 0，说明上面的衰减确实是插件做的）", v);
    check(near(v, 0, 0.1), text);
    CFRelease(version);
    CFRelease(channels);
}

static void test_thermal(CFDictionaryRef params) {
    printf("\n[4] 温度模型（1500 Hz，0 dB 输入，相当于连续播放 60 秒）\n");
    Tone tone = {1500, 1, 0};
    Unit *u = make(params, &tone, 0);
    char text[160];
    if (!u) { check(0, "插件初始化失败"); return; }
    double hottest = 0;
    Level level = {0, 0, 1};
    for (int i = 0; i < 12; i++) {
        level = render(u, 5, NULL);
        hottest = fmax(hottest, parameter(u, kOLTemperature, kAudioUnitScope_Part));
        if (level.bad) break;
    }
    double temperature = parameter(u, kOLTemperature, kAudioUnitScope_Part), gain = 20 * log10(level.rms * M_SQRT2);
    u->Close(u);
    snprintf(text, sizeof text, "模型温度最高 %.1f℃，最后 %.1f℃（上限 120，容许 130），增益 %.2f dB", hottest, temperature, gain);
    check(!level.bad && hottest > 60 && hottest <= 130 && temperature <= 121 && gain < -5, text);
}

static int by_value(const void *a, const void *b) { float x = *(const float *)a, y = *(const float *)b; return (x > y) - (x < y); }
static double ms(struct timeval t) { return (double)t.tv_sec * 1e3 + t.tv_usec / 1e3; }

static void test_speed(CFDictionaryRef params, int judge) {
    enum { SECONDS = 30 };
    static float wall[SECONDS * 48000 / FRAMES + 1];
    printf("\n[5] 耗时（双声道噪声 %d 秒，每块 %d 帧 = %.2f ms）\n", SECONDS, FRAMES, BUDGET_MS);
    Tone tone = {-1, 0.5, 0};
    Unit *u = make(params, &tone, 0);
    if (!u) { check(0, "插件初始化失败"); return; }
    struct rusage a, b;
    long blocks = (long)(SECONDS * FS / FRAMES);
    getrusage(RUSAGE_SELF, &a);
    Level level = render(u, SECONDS, wall);
    getrusage(RUSAGE_SELF, &b);
    u->Close(u);
    double user = (ms(b.ru_utime) - ms(a.ru_utime)) / (double)blocks, sys = (ms(b.ru_stime) - ms(a.ru_stime)) / (double)blocks;
    qsort(wall, (size_t)blocks, sizeof *wall, by_value);
    printf("  每块 CPU：用户态 %.3f ms，内核态 %.3f ms，合计占一个核 %.1f%%\n", user, sys, (user + sys) / BUDGET_MS * 100);
    printf("  每块历时：中位 %.3f ms，99%% %.3f ms，最长 %.3f ms\n", (double)wall[blocks / 2], (double)wall[blocks * 99 / 100], (double)wall[blocks - 1]);
    printf("  （含造噪声的开销；内核态里包括陷入模拟的 LSE 指令，一条约 0.45 微秒，插件自己的渲染路径上应为 0 条）\n");
    if (!judge) return;
    check(!level.bad && (user + sys) <= BUDGET_MS * 0.10, "每块 CPU 不超过时长的 10%");
    check((double)wall[blocks * 99 / 100] <= BUDGET_MS * 0.25, "99% 的块不超过时长的 25%");
}

static int count_in_log(const char *path, const char *needle) {
    FILE *f = fopen(path, "r");
    char line[4096];
    int n = 0;
    while (f && fgets(line, sizeof line, f)) n += strstr(line, needle) != NULL;
    if (f) fclose(f);
    return n;
}

int main(int argc, char **argv) {
    const char *log = "spp3_check.log";
    int judge = 1, option;
    while ((option = getopt(argc, argv, "np:l:")) != -1) {
        if (option == 'n') judge = 0;
        else if (option == 'p') PLUGIN = optarg;
        else if (option == 'l') log = optarg;
        else usage("不认识的选项");
    }
    if (optind + 1 != argc) usage("缺参数文件");
    if (!getenv("SPP3_CHECK_CHILD")) {          // os_log 只在进程启动时看这个变量：设好后重新执行自己
        setenv("OS_ACTIVITY_DT_MODE", "1", 1);
        setenv("SPP3_CHECK_CHILD", "1", 1);
        execv(argv[0], argv);
        usage("请用带路径的命令运行，如 ./spp3_check");
    }
    if (!freopen(log, "w", stderr)) usage("日志文件写不了（换个可写的目录）");
    setvbuf(stderr, NULL, _IOLBF, 0);
    for (int i = 0; i < 5; i++) {
        struct sigaction action = {.sa_sigaction = on_crash, .sa_flags = SA_SIGINFO | SA_RESETHAND};
        sigaction((int[]){SIGILL, SIGTRAP, SIGSEGV, SIGBUS, SIGABRT}[i], &action, NULL);
    }
    signal(SIGALRM, on_timeout);
    alarm(TIMEOUT);
    mach_timebase_info_data_t base;
    mach_timebase_info(&base);
    ticks_per_ms = 1000000ull * base.denom / base.numer;

    CFDataRef data = slurp(argv[optind]);
    if (!data) usage("读不到参数文件");
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    char hex[2 * CC_SHA256_DIGEST_LENGTH + 1];
    CC_SHA256(CFDataGetBytePtr(data), (CC_LONG)CFDataGetLength(data), digest);
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    if (strcmp(hex, PARAMS_SHA256)) usage("参数文件不是 iPadOS 15.8.8 里 J81 的那份");
    CFDictionaryRef params = parse(data);
    if (!params) usage("参数文件解析不了");
    void *image = dlopen(PLUGIN, RTLD_NOW);
    if (!image) { printf("%s\n", dlerror()); usage("插件加载不了"); }
    factory = (Factory)dlsym(image, "AUSpeakerProtectionV3Factory");
    if (!factory) usage("插件里没有 AUSpeakerProtectionV3Factory");
    Dl_info where;
    dladdr((void *)factory, &where);
    image_base = (uintptr_t)where.dli_fbase;

    char model[64] = "?", os[64] = "?";
    size_t n = sizeof model;
    sysctlbyname("hw.model", model, &n, NULL, 0);
    n = sizeof os;
    sysctlbyname("kern.osversion", os, &n, NULL, 0);
    printf("spp3 离线试算（不出声）：%s，%s，插件 %s\n", model, os, where.dli_fname);
    uint64_t start = mach_absolute_time();
    test_table(params);
    test_scaling(data, params);
    test_failsafe(data, params);
    test_thermal(params);
    test_speed(params, judge);
    printf("\n[6] 插件日志（全文在 %s）\n", log);
    char text[128];
    int missing = count_in_log(log, "Essential plist parsing did not succeed"), unsupported = count_in_log(log, "is not supported");
    snprintf(text, sizeof text, "只在 [3] 的坏参数上报错：参数缺失 %d 条（应大于 0），版本不支持 %d 条（应为 1）", missing, unsupported);
    check(missing > 0 && unsupported == 1, text);
    printf("\n用时 %.0f 秒。结果：%s\n", (double)(mach_absolute_time() - start) / (double)ticks_per_ms / 1e3, failures ? "不通过，不要外放" : "全部通过");
    return failures != 0;
}
