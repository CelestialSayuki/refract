// 扬声器 DSP 图的离线试算：用系统自己的 ASDDSPGraph（MacAudio.driver 用的就是它）把改好的图建起来、渲染正弦，只看输出数值。
// 不打开音频设备，不出声；除日志文件外不写任何东西。
// 12.6 的 ASDDSPGraph 没有可以直接调的渲染接口：在 iPad 上只核对建图、属性和参数，渲染结果看 Mac 上的（用同一份 12.6 插件）。
//   graph_check [-p 插件] [-l 日志] <graph_files.py 生成的目录>
//     -p  在本进程里注册这份插件，代替系统里的 aufx spp3（在 Mac 上用）
// 退出码：0 通过，1 不通过，2 用法或环境不对（没有开始试算），3 崩溃或超时。
#import <AudioToolbox/AudioToolbox.h>
#import <Foundation/Foundation.h>
#import <dlfcn.h>
#import <mach/mach_time.h>
#import <sys/resource.h>

#define FS 48000
#define MAX_FRAMES 4096
#define TIMEOUT 300

// ASDDSPGraph 的块参数，布局取自方法的类型编码（main 里核对）
typedef struct { AudioTimeStamp when; AudioBufferList *list; UInt32 frames; } GraphData;
typedef struct { double rate; UInt32 frames; } GraphSlice;
typedef BOOL (^Preflight)(const GraphSlice *, GraphData *, UInt32, GraphData *, UInt32);
typedef BOOL (^Process)(const GraphData *, UInt32, GraphData *, UInt32);
typedef struct { UInt32 n; AudioBuffer b[2]; } Stereo;

@interface NSObject (AudioServerDriver)
+ (id)compileText:(NSString *)text withSubstitutions:(NSDictionary *)values includingPaths:(NSArray *)paths;
- (BOOL)setVariableSliceDuration:(long long)frames forSampleRate:(long long)rate;
- (BOOL)setAUStrip:(NSDictionary *)strip;
- (BOOL)setPropertyStrip:(NSDictionary *)strip;
- (BOOL)setParameter:(float)value forID:(UInt32)number;
- (BOOL)configure;
- (BOOL)initialize;
- (NSUInteger)numberOfOutputs;
- (Preflight)preflightBlock;
- (Process)processBlock;
@end

static NSString *directory;
static int failures;

static void check(BOOL ok, NSString *what) {
    printf("  %s  %s\n", ok ? "通过  " : "不通过", what.UTF8String);
    failures += !ok;
    fflush(stdout);
}

static void stop(NSString *why) {
    printf("没有开始试算：%s\n用法：graph_check [-p 插件] [-l 日志] <graph_files.py 生成的目录>\n", why.UTF8String);
    exit(2);
}

static void on_signal(int sig) {
    const char *text = sig == SIGALRM ? "\n不通过：超过时限，已自动停止\n" : "\n不通过：崩溃\n";
    write(STDOUT_FILENO, text, strlen(text));
    _exit(3);
}

static NSString *in_directory(NSString *name) { return [directory stringByAppendingPathComponent:name]; }

static id compile(NSString *text) {
    Class interpreter = NSClassFromString(@"ASDDSPGraphInterpreter");
    SEL selector = @selector(compileText:withSubstitutions:includingPaths:);
    id target = [interpreter respondsToSelector:selector] ? (id)interpreter : [interpreter new];
    if (![target respondsToSelector:selector]) stop(@"这个系统的 ASDDSPGraphInterpreter 接口不同");
    return [target compileText:text withSubstitutions:@{@"fs": @"48000", @"numChansOut": @"2"} includingPaths:@[]];
}

// 建图、设均衡和插件属性、配置、初始化；建不起来返回 nil（MacAudio.driver 这时没有声音）。*applied：属性是否设成功
static id make(NSString *file, NSString *properties, BOOL *applied) {
    NSString *text = [NSString stringWithContentsOfFile:in_directory(file) encoding:NSUTF8StringEncoding error:nil];
    id graph = text ? compile(text) : nil;
    if (![graph setVariableSliceDuration:MAX_FRAMES forSampleRate:FS]) return nil;
    if (![graph setAUStrip:[NSDictionary dictionaryWithContentsOfFile:in_directory(@"builtin_speaker_out_2ch.austrip")]]) return nil;
    BOOL ok = !properties || [graph setPropertyStrip:[NSDictionary dictionaryWithContentsOfFile:in_directory(properties)]];
    if (applied) *applied = ok;
    if (![graph configure] || ![graph initialize]) return nil;
    [graph setParameter:0 forID:'mvol'];
    [graph setParameter:0 forID:'mmut'];
    return graph;
}

typedef struct { double gain[2]; int breaks; double cpu, longest; } Result;      // 增益 dB、波形断点数、每秒音频占的 CPU 毫秒、最长一次毫秒

static Result render(id graph, double frequency, double db, UInt32 frames, double seconds) {
    static float in[2][MAX_FRAMES], out[4][2][MAX_FRAMES];
    Result r = {{NAN, NAN}, 0, 0, 0};
    Preflight preflight = [graph preflightBlock];
    Process process = [graph processBlock];
    UInt32 outputs = (UInt32)[graph numberOfOutputs];
    if (!preflight || !process || outputs > 4) return r;
    double amplitude = pow(10, db / 20), step = 2 * M_PI * frequency / FS, sum[2] = {0, 0}, last[2] = {0, 0};
    long fed = 0, position = 0, total = (long)(seconds * FS), counted = 0;
    mach_timebase_info_data_t base;
    mach_timebase_info(&base);
    struct rusage before, after;
    getrusage(RUSAGE_SELF, &before);
    while (position < total) {
        Stereo source = {2, {{1, sizeof in[0], in[0]}, {1, sizeof in[1], in[1]}}}, sink[4];
        GraphData input = {.when = {.mSampleTime = position, .mFlags = kAudioTimeStampSampleTimeValid}, .list = (AudioBufferList *)&source, .frames = frames}, output[4];
        for (UInt32 k = 0; k < outputs; k++) {
            sink[k].n = 2;
            for (int c = 0; c < 2; c++) sink[k].b[c] = (AudioBuffer){1, frames * 4, out[k][c]};
            output[k] = (GraphData){input.when, (AudioBufferList *)&sink[k], frames};
        }
        GraphSlice slice = {FS, frames};
        uint64_t start = mach_absolute_time();
        if (!preflight(&slice, &input, 1, output, outputs) || input.frames > MAX_FRAMES) return r;
        for (UInt32 i = 0; i < input.frames; i++) {
            in[0][i] = (float)(amplitude * sin(step * (double)(fed + i)));
            in[1][i] = in[0][i] / 2;
        }
        fed += input.frames;
        for (int c = 0; c < 2; c++) source.b[c].mDataByteSize = input.frames * 4;
        for (UInt32 k = 0; k < outputs; k++) {
            output[k].list = (AudioBufferList *)&sink[k];
            output[k].frames = frames;
        }
        if (!process(&input, 1, output, outputs)) return r;
        r.longest = fmax(r.longest, (double)(mach_absolute_time() - start) * base.numer / base.denom / 1e6);
        for (int c = 0; c < 2; c++) {
            const float *p = sink[0].b[c].mData;
            for (UInt32 i = 0; i < frames; i++) {
                if (!(fabsf(p[i]) < 1e6f)) return r;
                if (position < total / 2) continue;
                sum[c] += (double)p[i] * p[i];
                if (c) continue;
                counted++;
                if (counted > 2) r.breaks += fabs(p[i] - 2 * cos(step) * last[1] + last[0]) > amplitude * 0.02;     // 正弦满足二阶递推，丢样本就会跳
                last[0] = last[1];
                last[1] = p[i];
            }
        }
        position += frames;
    }
    getrusage(RUSAGE_SELF, &after);
    r.cpu = ((double)(after.ru_utime.tv_sec - before.ru_utime.tv_sec + after.ru_stime.tv_sec - before.ru_stime.tv_sec) * 1e3 +
             (double)(after.ru_utime.tv_usec - before.ru_utime.tv_usec + after.ru_stime.tv_usec - before.ru_stime.tv_usec) / 1e3) / seconds;
    for (int c = 0; c < 2; c++) r.gain[c] = 20 * log10(sqrt(sum[c] / (double)counted) * M_SQRT2 / (c ? amplitude / 2 : amplitude) + 1e-12);
    return r;
}

static BOOL near(double value, double want, double tolerance) { return fabs(value - want) <= tolerance; }        // NAN 时为假

static const double FREQUENCY[] = {100, 300, 1500};
enum { NF = 3 };
static double plain[NF];                                        // 没有插件的图：-3 dB、200 Hz 高通
static const double PLAIN[NF] = {-15.30, -3.78, -3.00};
static const double PLUGIN_QUIET[NF] = {-0.45, -2.68, -0.92};   // 小信号时插件自己的频响，同 spp3_check 的对照表

static void test_plain(void) {
    printf("\n[1] 没有插件的图（-40 dB 输入）\n");
    for (int f = 0; f < NF; f++) {
        plain[f] = render(make(@"plain.dspg", nil, NULL), FREQUENCY[f], -40, 512, 2).gain[0];
        check(near(plain[f], PLAIN[f], 0.1), [NSString stringWithFormat:@"%4.0f Hz：%.2f dB（应为 %.2f）", FREQUENCY[f], plain[f], PLAIN[f]]);
    }
}

static void test_quiet(void) {
    printf("\n[2] 接上插件，小信号（-40 dB 输入，右声道再低 6 dB）：只多出插件自己的频响，波形不断\n");
    const UInt32 frames[] = {512, 480, 1024, 441};
    for (int n = 0; n < 4; n++) for (int f = 0; f < NF; f++) {
        BOOL applied = NO;
        Result r = render(make(@"protected.dspg", @"good.propstrip", &applied), FREQUENCY[f], -40, frames[n], 2);
        double a = r.gain[0] - plain[f], b = r.gain[1] - plain[f];
        check(applied && near(a, PLUGIN_QUIET[f], 0.2) && near(b, PLUGIN_QUIET[f], 0.2) && !r.breaks,
              [NSString stringWithFormat:@"每次 %4u 帧，%4.0f Hz：左 %.2f 右 %.2f dB（应为 %.2f），断点 %d", frames[n], FREQUENCY[f], a, b, PLUGIN_QUIET[f], r.breaks]);
    }
}

static void test_failsafe(void) {
    printf("\n[3] 参数出问题时不直通（应比没有插件的图低 20 dB）；插件找不到时图建不起来\n");
    NSDictionary *cases = @{@"没有设参数": @"", @"参数文件不存在": @"missing.propstrip", @"参数版本不对": @"version.propstrip"};
    for (NSString *name in cases) {
        NSString *properties = cases[name];
        id graph = make(@"protected.dspg", properties.length ? properties : nil, NULL);
        double v = graph ? render(graph, 1500, 0, 512, 2).gain[0] - plain[2] : -INFINITY;
        check(v < -19.9, [NSString stringWithFormat:@"%@：%@", name, graph ? [NSString stringWithFormat:@"%.2f dB", v] : @"图建不起来，没有声音"]);
    }
    check(!make(@"no_plugin.dspg", nil, NULL), @"插件找不到：图建不起来，没有声音");
}

static void test_loud(void) {
    printf("\n[4] 大信号被压住（0 dB 输入，相对没有插件的图）\n");
    Result r = render(make(@"protected.dspg", @"good.propstrip", NULL), 300, 0, 512, 3);
    check(near(r.gain[0] - plain[1], -5.8, 0.3), [NSString stringWithFormat:@"300 Hz：%.2f dB（应约 -5.8，小信号时是 %.2f）", r.gain[0] - plain[1], PLUGIN_QUIET[1]]);
}

static void test_speed(void) {
    printf("\n[5] 耗时（整张图，每次 512 帧 = 10.67 ms）\n");
    Result r = render(make(@"protected.dspg", @"good.propstrip", NULL), 1500, -6, 512, 20);
    check(r.cpu <= 150 && r.cpu > 0, [NSString stringWithFormat:@"占一个核 %.1f%%（不超过 15%%），最长一次 %.2f ms", r.cpu / 10, r.longest]);
}

static void test_build_only(void) {
    printf("\n[1] 建图（这个系统不能离线渲染，只核对能不能建起来、属性设没设上）\n");
    BOOL applied = NO;
    check(make(@"plain.dspg", nil, NULL) != nil, @"没有插件的图能建起来");
    check(make(@"protected.dspg", @"good.propstrip", &applied) && applied, @"接上插件的图能建起来，J81 参数和开环都设上了");
    for (NSString *name in @[@"missing", @"version"]) {
        applied = YES;
        make(@"protected.dspg", [name stringByAppendingString:@".propstrip"], &applied);
        check(!applied, [NSString stringWithFormat:@"%@：属性报错（插件这时固定衰减 20 dB，见 spp3_check 的 [3]）", [name isEqual:@"missing"] ? @"参数文件不存在" : @"参数版本不对"]);
    }
    check(!make(@"no_plugin.dspg", nil, NULL), @"插件找不到：图建不起来，没有声音");
}

static BOOL encoded(NSString *selector, const char *want) {       // 块的签名和本文件写的一致才敢调用
    NSString *text = [NSString stringWithContentsOfFile:in_directory(@"plain.dspg") encoding:NSUTF8StringEncoding error:nil];
    id graph = compile(text);
    if (![graph respondsToSelector:NSSelectorFromString(selector)]) return NO;
    struct Block { void *isa; int flags, reserved; void *invoke; struct { unsigned long reserved, size; const char *rest[3]; } *descriptor; };
    id block = [selector isEqual:@"processBlock"] ? (id)[graph processBlock] : (id)[graph preflightBlock];
    if (!block) return NO;
    const struct Block *b = (__bridge const void *)block;
    const char *actual = b->flags & (1 << 30) ? b->descriptor->rest[b->flags & (1 << 25) ? 2 : 0] : "";
    return !strcmp(actual, want);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        const char *plugin = NULL, *log = "graph_check.log";
        int option;
        while ((option = getopt(argc, argv, "p:l:")) != -1) {
            if (option == 'p') plugin = optarg;
            else if (option == 'l') log = optarg;
            else stop(@"不认识的选项");
        }
        if (optind + 1 != argc) stop(@"缺目录");
        directory = @(argv[optind]);
        if (!getenv("SPP3_CHECK_CHILD")) {                      // 同 spp3_check：让 os_log 也写到 stderr
            setenv("OS_ACTIVITY_DT_MODE", "1", 1);
            setenv("SPP3_CHECK_CHILD", "1", 1);
            execv(argv[0], argv);
            stop(@"请用带路径的命令运行，如 ./graph_check");
        }
        if (!freopen(log, "w", stderr)) stop(@"日志文件写不了（换个可写的目录）");
        int signals[] = {SIGILL, SIGTRAP, SIGSEGV, SIGBUS, SIGABRT, SIGALRM};
        for (int i = 0; i < 6; i++) signal(signals[i], on_signal);
        alarm(TIMEOUT);
        AudioComponentDescription spp3 = {'aufx', 'spp3', 'appl', 0, 0};
        if (plugin) {
            void *image = dlopen(plugin, RTLD_NOW);
            AudioComponentFactoryFunction factory = image ? (AudioComponentFactoryFunction)dlsym(image, "AUSpeakerProtectionV3Factory") : NULL;
            if (!factory) stop(@"插件加载不了");
            AudioComponentDescription registered = {'aufx', 'spp3', 'appl', kAudioComponentFlag_SandboxSafe, 0};
            AudioComponentRegister(&registered, CFSTR("Apple: AUSpeakerProtectionV3"), 1, factory);
        }
        if (!AudioComponentFindNext(NULL, &spp3)) stop(@"系统里找不到 aufx spp3");
        if (!dlopen("/System/Library/PrivateFrameworks/AudioServerDriver.framework/AudioServerDriver", RTLD_NOW)) stop(@"AudioServerDriver 加载不了");
        if (!NSClassFromString(@"ASDDSPGraphInterpreter")) stop(@"没有 ASDDSPGraphInterpreter");
        printf("扬声器 DSP 图离线试算（不出声）\n");
        #define DATA "{ASDDSPGraphData={AudioTimeStamp=dQdQ{SMPTETime=ssIIIssss}II}^{AudioBufferList}I}"
        if (!encoded(@"processBlock", "B32@?0r^" DATA "8I16^" DATA "20I28") ||
            !encoded(@"preflightBlock", "B40@?0r^{ASDDSPGraphSliceDuration=dI}8^" DATA "16I24^" DATA "28I36")) {
            test_build_only();
        } else {
            test_plain();
            test_quiet();
            test_failsafe();
            test_loud();
            test_speed();
        }
        printf("\n结果：%s\n", failures ? "不通过，不要装这份调音" : "全部通过");
    }
    return failures != 0;
}
