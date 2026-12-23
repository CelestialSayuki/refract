#import "status.h"
#import "settings.h"
#import <IOKit/IOKitLib.h>
#import <Metal/Metal.h>
#include <mach/mach.h>
#include <sys/sysctl.h>

// ---- 读数 ----
typedef struct {
    double memUsed, memTotal, swapUsed, swapTotal;     // 字节
    int pressure;                                       // 1 正常 2 紧张 4 严重
    double cpu, gpu;                                    // 0–1，-1 = 读不到
    double soc, battery;                                // °C，0 = 读不到
    int percent, health, cycles;                        // -1 = 读不到
    double watts;                                       // 正 = 充电，负 = 耗电
    BOOL external;
} Sample;

// IOKit 的 HID 温度传感器（PMU、SoC、电池），没有公开头文件
typedef struct __Client *ClientRef;
extern ClientRef IOHIDEventSystemClientCreate(CFAllocatorRef);
extern void IOHIDEventSystemClientSetMatching(ClientRef, CFDictionaryRef);
extern CFArrayRef IOHIDEventSystemClientCopyServices(ClientRef);
extern CFTypeRef IOHIDServiceClientCopyEvent(CFTypeRef service, int64_t type, int32_t options, int64_t timestamp);
extern CFTypeRef IOHIDServiceClientCopyProperty(CFTypeRef service, CFStringRef key);
extern double IOHIDEventGetFloatValue(CFTypeRef event, int32_t field);
#define TEMPERATURE 15

static void temperatures(double *soc, double *battery) {
    static NSMutableArray *dies, *cells;
    static ClientRef client;                    // 服务对象用着时它要活着
    if (!client) {
        dies = [NSMutableArray new];
        cells = [NSMutableArray new];
        client = IOHIDEventSystemClientCreate(NULL);
        if (!client) return;
        IOHIDEventSystemClientSetMatching(client, (__bridge CFDictionaryRef)@{@"PrimaryUsagePage": @0xff00, @"PrimaryUsage": @5});
        for (id s in CFBridgingRelease(IOHIDEventSystemClientCopyServices(client))) {
            NSString *name = CFBridgingRelease(IOHIDServiceClientCopyProperty((__bridge CFTypeRef)s, CFSTR("Product")));
            if ([name hasPrefix:@"PMGR SOC Die"]) [dies addObject:s];
            else if ([name isEqual:@"gas gauge battery"]) [cells addObject:s];
        }
    }
    double (^hottest)(NSArray *) = ^(NSArray *list) {
        double t = 0;
        for (id s in list) {
            CFTypeRef e = IOHIDServiceClientCopyEvent((__bridge CFTypeRef)s, TEMPERATURE, 0, 0);
            if (!e) continue;
            t = MAX(t, IOHIDEventGetFloatValue(e, TEMPERATURE << 16));
            CFRelease(e);
        }
        return t;
    };
    *soc = hottest(dies);
    *battery = hottest(cells);
}

static NSDictionary *registry(const char *cls) {
    io_service_t s = IOServiceGetMatchingService(kIOMasterPortDefault, IOServiceMatching(cls));
    if (!s) return nil;
    CFMutableDictionaryRef p = NULL;
    IORegistryEntryCreateCFProperties(s, &p, NULL, 0);
    IOObjectRelease(s);
    return CFBridgingRelease(p);
}

static double cpuLoad(void) {                   // 与上一次读数之间的平均
    static uint64_t busy0, all0;
    host_cpu_load_info_data_t c;
    mach_msg_type_number_t n = HOST_CPU_LOAD_INFO_COUNT;
    static host_t host;
    if (!host) host = mach_host_self();
    if (host_statistics(host, HOST_CPU_LOAD_INFO, (host_info_t)&c, &n)) return -1;
    uint64_t busy = (uint64_t)c.cpu_ticks[CPU_STATE_USER] + c.cpu_ticks[CPU_STATE_SYSTEM] + c.cpu_ticks[CPU_STATE_NICE];
    uint64_t all = busy + c.cpu_ticks[CPU_STATE_IDLE];
    double v = all0 && all > all0 && busy >= busy0 ? (double)(busy - busy0) / (all - all0) : -1;
    busy0 = busy;
    all0 = all;
    return v;
}

static Sample sample(void) {
    Sample s = {.cpu = cpuLoad(), .gpu = -1, .percent = -1, .health = -1, .cycles = -1, .pressure = 1};
    uint64_t total = 0;
    size_t n = sizeof total;
    sysctlbyname("hw.memsize", &total, &n, NULL, 0);
    s.memTotal = total;
    vm_statistics64_data_t v;
    mach_msg_type_number_t count = HOST_VM_INFO64_COUNT;
    static host_t host;
    if (!host) host = mach_host_self();
    if (!host_statistics64(host, HOST_VM_INFO64, (host_info64_t)&v, &count))    // 同"活动监视器"：App + 联动 + 已压缩
        s.memUsed = ((double)v.internal_page_count - v.purgeable_count + v.wire_count + v.compressor_page_count) * vm_kernel_page_size;
    struct xsw_usage swap = {0};
    n = sizeof swap;
    sysctlbyname("vm.swapusage", &swap, &n, NULL, 0);
    s.swapUsed = swap.xsu_used;
    s.swapTotal = swap.xsu_total;
    n = sizeof s.pressure;
    sysctlbyname("kern.memorystatus_vm_pressure_level", &s.pressure, &n, NULL, 0);
    NSNumber *gpu = registry("IOAccelerator")[@"PerformanceStatistics"][@"Device Utilization %"];
    if (gpu) s.gpu = MIN(gpu.doubleValue / 100, 1);
    temperatures(&s.soc, &s.battery);
    NSDictionary *b = registry("AppleARMPMUCharger") ?: registry("AppleSmartBattery");
    if (b[@"CurrentCapacity"]) {
        s.percent = [b[@"CurrentCapacity"] intValue];
        s.cycles = b[@"CycleCount"] ? [b[@"CycleCount"] intValue] : -1;
        double design = [b[@"DesignCapacity"] doubleValue], now = [b[@"AppleRawMaxCapacity"] doubleValue];
        if (design > 0 && now > 0) s.health = MIN(100, (int)round(now / design * 100));
        s.watts = [b[@"Voltage"] doubleValue] / 1000 * [b[@"Amperage"] longLongValue] / 1000;
        s.external = [b[@"ExternalConnected"] boolValue];
        if (!s.battery) s.battery = [b[@"Temperature"] doubleValue] / 100;
    }
    return s;
}

static NSString *bytes(double b) { return [NSByteCountFormatter stringFromByteCount:(long long)b countStyle:NSByteCountFormatterCountStyleMemory]; }
static NSString *F(NSString *format, ...) {
    va_list a;
    va_start(a, format);
    NSString *s = [[NSString alloc] initWithFormat:format locale:NSLocale.currentLocale arguments:a];
    va_end(a);
    return s;
}

// ---- 方块 ----
@interface Gauge : Flip
@property (copy) NSString *symbol, *title, *big, *small;
@property double level;                         // 0–1；< 0 不画条
@property (strong) NSColor *color;
@end
@implementation Gauge
- (void)drawRect:(NSRect)dirty {
    NSRect b = self.bounds;
    CGFloat w = NSWidth(b);
    [CCard() setFill];
    [[NSBezierPath bezierPathWithRoundedRect:b xRadius:14 yRadius:14] fill];
    NSImage *i = Sym(_symbol, 14, NSFontWeightMedium, NSColor.secondaryLabelColor);
    [i drawInRect:NSMakeRect(28 - i.size.width / 2, 23 - i.size.height / 2, i.size.width, i.size.height) fromRect:NSZeroRect
        operation:NSCompositingOperationSourceOver fraction:1 respectFlipped:YES hints:nil];
    NSMutableParagraphStyle *cut = [NSMutableParagraphStyle new];
    cut.lineBreakMode = NSLineBreakByTruncatingTail;
    NSDictionary *(^style)(CGFloat, NSFontWeight, NSColor *) = ^(CGFloat z, NSFontWeight k, NSColor *c) {
        return @{NSFontAttributeName: [NSFont monospacedDigitSystemFontOfSize:z weight:k], NSForegroundColorAttributeName: c,
                 NSParagraphStyleAttributeName: cut};
    };
    [_title drawInRect:NSMakeRect(46, 14, w - 62, 18) withAttributes:style(13, NSFontWeightMedium, NSColor.secondaryLabelColor)];
    [_big drawInRect:NSMakeRect(18, 37, w - 36, 28) withAttributes:style(21, NSFontWeightSemibold, NSColor.labelColor)];
    [_small drawInRect:NSMakeRect(18, 65, w - 36, 18) withAttributes:style(12.5, NSFontWeightRegular, NSColor.secondaryLabelColor)];
    if (_level < 0) return;
    NSRect bar = NSMakeRect(18, 92, w - 36, 6);
    [CFill() setFill];
    [[NSBezierPath bezierPathWithRoundedRect:bar xRadius:3 yRadius:3] fill];
    bar.size.width = MAX(6, NSWidth(bar) * MIN(_level, 1));
    [(_color ?: NSColor.controlAccentColor) setFill];
    [[NSBezierPath bezierPathWithRoundedRect:bar xRadius:3 yRadius:3] fill];
}
- (NSString *)overflow {
    CGFloat w = NSWidth(self.bounds) - 36;
    if ([_small sizeWithAttributes:@{NSFontAttributeName: [NSFont monospacedDigitSystemFontOfSize:12.5 weight:NSFontWeightRegular]}].width > w) return _small;
    return [_big sizeWithAttributes:@{NSFontAttributeName: [NSFont monospacedDigitSystemFontOfSize:21 weight:NSFontWeightSemibold]}].width > w ? _big : nil;
}
- (BOOL)isAccessibilityElement { return YES; }
- (NSAccessibilityRole)accessibilityRole { return NSAccessibilityStaticTextRole; }
- (id)accessibilityValue { return [NSString stringWithFormat:@"%@: %@. %@", _title, _big, _small]; }
@end

#define PERIOD 2.0
@implementation StatusGrid {
    NSArray<Gauge *> *_g;
    NSTimer *_timer;
    NSString *_gpu;
    int _cores;
}
- (instancetype)init {
    if ((self = [super init])) {
        id<MTLDevice> d = MTLCreateSystemDefaultDevice();
        _gpu = d.name;
        size_t n = sizeof _cores;
        sysctlbyname("hw.ncpu", &_cores, &n, NULL, 0);
        NSArray *defs = @[@[@"memorychip", L(@"Memory")], @[@"internaldrive", L(@"Swap")], @[@"cpu", L(@"Processor")],
                          @[@"cube", L(@"Graphics")], @[@"thermometer", L(@"Temperature")], @[@"battery.100", L(@"Battery")]];
        NSMutableArray *g = [NSMutableArray new];
        for (NSArray *x in defs) {
            Gauge *v = [Gauge new];
            v.symbol = x[0];
            v.title = x[1];
            [self addSubview:v];
            [g addObject:v];
        }
        _g = g;
        cpuLoad();                              // 起点；第一次读数要有间隔
        [self update];
    }
    return self;
}
- (void)viewDidMoveToWindow {
    [super viewDidMoveToWindow];
    [_timer invalidate];
    _timer = nil;
    if (!self.window) return;                   // 换到别的页：停
    __weak StatusGrid *me = self;
    [NSTimer scheduledTimerWithTimeInterval:0.3 repeats:NO block:^(NSTimer *t) { [me update]; }];
    _timer = [NSTimer scheduledTimerWithTimeInterval:PERIOD repeats:YES block:^(NSTimer *t) {
        if (me.window.occlusionState & NSWindowOcclusionStateVisible) [me update];
        if (!me) [t invalidate];
    }];
    _timer.tolerance = 0.3;
}
- (void)set:(int)i big:(NSString *)big small:(NSString *)small level:(double)level color:(NSColor *)color {
    Gauge *g = _g[i];
    if ([g.big isEqual:big] && [g.small isEqual:small] && fabs(g.level - level) < 0.005 && g.color == color) return;
    g.big = big;
    g.small = small;
    g.level = level;
    g.color = color;
    [g setNeedsDisplay:YES];
}
- (void)update {
    Sample s = sample();
    NSColor *ok = NSColor.controlAccentColor, *warn = NSColor.systemOrangeColor, *bad = NSColor.systemRedColor;
    NSString *percent = @"%.0f %%", *none = @"—";
    [self set:0 big:F(@"%@ / %@", bytes(s.memUsed), bytes(s.memTotal))
        small:s.pressure >= 4 ? L(@"Memory pressure: critical") : s.pressure >= 2 ? L(@"Memory pressure: high") : L(@"Memory pressure: normal")
        level:s.memTotal ? s.memUsed / s.memTotal : -1 color:s.pressure >= 4 ? bad : s.pressure >= 2 ? warn : ok];
    [self set:1 big:bytes(s.swapUsed) small:s.swapTotal ? F(L(@"%@ set aside on disk"), bytes(s.swapTotal)) : L(@"Not needed right now")
        level:s.swapTotal ? s.swapUsed / s.swapTotal : 0 color:ok];
    [self set:2 big:s.cpu < 0 ? none : F(percent, s.cpu * 100) small:F(L(@"%d cores"), _cores) level:MAX(s.cpu, 0) color:s.cpu > 0.9 ? warn : ok];
    [self set:3 big:s.gpu < 0 ? none : F(percent, s.gpu * 100) small:_gpu ? F(L(@"%@, acceleration on"), _gpu) : L(@"No acceleration")
        level:MAX(s.gpu, 0) color:!_gpu ? bad : ok];
    NSProcessInfoThermalState heat = NSProcessInfo.processInfo.thermalState;
    [self set:4 big:s.soc > 0 ? F(@"%.0f °C", s.soc) : none
        small:heat >= NSProcessInfoThermalStateSerious ? L(@"Hot: the iPad slows itself down") : heat == NSProcessInfoThermalStateFair ? L(@"Getting warm")
              : s.battery > 0 ? F(L(@"Battery at %.0f °C"), s.battery) : L(@"Normal")
        level:s.soc > 0 ? s.soc / 100 : -1 color:heat >= NSProcessInfoThermalStateSerious ? bad : heat ? warn : ok];
    NSString *power = s.watts > 0.05 ? F(L(@"charging at %.1f W"), s.watts) : s.external ? L(@"plugged in") : F(L(@"using %.1f W"), -s.watts);
    [self set:5 big:s.percent < 0 ? none : [NSString stringWithFormat:@"%@ · %@", F(percent, (double)s.percent), power]
        small:s.health < 0 ? @"" : F(L(@"Health %d %%, %d cycles"), s.health, MAX(s.cycles, 0))
        level:s.percent / 100.0 color:s.percent <= 10 && !s.external ? bad : NSColor.systemGreenColor];
}
@end

// ---- 诊断文本 ----
NSString *StatusScrub(NSString *t) {
    NSMutableString *s = [t mutableCopy];
    void (^literal)(NSString *, NSString *) = ^(NSString *what, NSString *with) {
        if (what.length < 2) return;
        NSString *p = [NSString stringWithFormat:@"(?<![\\p{L}\\p{N}_])%@(?![\\p{L}\\p{N}_])", [NSRegularExpression escapedPatternForString:what]];
        [s replaceOccurrencesOfString:p withString:with options:NSRegularExpressionSearch | NSCaseInsensitiveSearch range:NSMakeRange(0, s.length)];
    };
    void (^pattern)(NSString *, NSString *) = ^(NSString *p, NSString *with) {
        [s replaceOccurrencesOfString:p withString:with options:NSRegularExpressionSearch range:NSMakeRange(0, s.length)];
    };
    pattern(@"/Users/(?!Shared)[^/\\s\"']+", @"/Users/<user>");
    literal(NSFullUserName(), @"<user>");
    for (NSString *part in [NSFullUserName() componentsSeparatedByString:@" "]) literal(part, @"<user>");
    literal(NSUserName(), @"<user>");
    NSString *host = NSProcessInfo.processInfo.hostName;
    literal(host, @"<host>");
    literal([host componentsSeparatedByString:@"."].firstObject, @"<host>");
    io_service_t root = IOServiceGetMatchingService(kIOMasterPortDefault, IOServiceMatching("IOPlatformExpertDevice"));
    if (root) {
        for (NSString *k in @[@"IOPlatformSerialNumber", @"IOPlatformUUID"]) {
            id v = CFBridgingRelease(IORegistryEntryCreateCFProperty(root, (__bridge CFStringRef)k, NULL, 0));
            if ([v isKindOfClass:NSString.class]) literal(v, @"<serial>");
        }
        IOObjectRelease(root);
    }
    pattern(@"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)*\\.[A-Za-z]{2,}", @"<mail>");
    pattern(@"(?i)\\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\\b", @"<uuid>");
    pattern(@"(?i)\\b[0-9a-f]{8}-[0-9a-f]{16}\\b", @"<id>");     // 新式 UDID
    pattern(@"(?i)\\b[0-9a-f]{2}([:-][0-9a-f]{2}){5}\\b", @"<mac>");
    pattern(@"\\b(?!127\\.0\\.0\\.1\\b)\\d{1,3}(\\.\\d{1,3}){3}\\b", @"<ip>");
    pattern(@"(?i)(?<![0-9a-f:])(fe80|f[cd][0-9a-f]{2}|2[0-9a-f]{3})(:[0-9a-f]{0,4}){2,7}(%\\w+)?", @"<ip>");
    pattern(@"(?i)\\b(0x)?[0-9a-f]{24,}\\b", @"<id>");       // UDID、哈希
    pattern(@"(?i)(ecid|serial|imei|udid)(\\w*)([\"']?\\s*[:=]\\s*[\"']?)[0-9a-z]+", @"$1$2$3<id>");
    return s;
}

static NSString *output(NSArray<NSString *> *args, NSTimeInterval limit) {
    NSTask *t = [NSTask new];
    NSPipe *p = [NSPipe pipe];
    t.launchPath = args[0];
    t.arguments = [args subarrayWithRange:NSMakeRange(1, args.count - 1)];
    t.standardOutput = p;
    t.standardError = NSFileHandle.fileHandleWithNullDevice;
    if (![t launchAndReturnError:NULL]) return @"";
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(limit * NSEC_PER_SEC)), dispatch_get_global_queue(0, 0), ^{
        if (t.running) [t terminate];
    });
    NSData *d = [p.fileHandleForReading readDataToEndOfFile];
    [t waitUntilExit];
    return [[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding] ?: @"";
}
static NSString *tail(NSString *s, NSUInteger lines) {
    NSArray *a = [s componentsSeparatedByString:@"\n"];
    return a.count <= lines ? s : [[a subarrayWithRange:NSMakeRange(a.count - lines, lines)] componentsJoinedByString:@"\n"];
}
static NSString *sysctlString(const char *name) {
    char b[1024] = "";
    size_t n = sizeof b - 1;
    return sysctlbyname(name, b, &n, NULL, 0) ? @"?" : @(b) ?: @"?";
}

// 崩溃报告只取这几项：程序名、时间、异常、最上面几个函数。原文里有路径、标识符，不放进来
static NSString *crashes(void) {
    NSMutableArray<NSURL *> *files = [NSMutableArray new];
    for (NSString *dir in @[@"/Library/Logs/DiagnosticReports", [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Logs/DiagnosticReports"]])
        for (NSURL *u in [NSFileManager.defaultManager contentsOfDirectoryAtURL:[NSURL fileURLWithPath:dir]
                                                     includingPropertiesForKeys:@[NSURLContentModificationDateKey] options:0 error:NULL])
            if ([u.pathExtension isEqual:@"ips"]) [files addObject:u];
    NSDate *(^when)(NSURL *) = ^(NSURL *u) {
        NSDate *d = nil;
        [u getResourceValue:&d forKey:NSURLContentModificationDateKey error:NULL];
        return d ?: NSDate.distantPast;
    };
    [files sortUsingComparator:^(NSURL *a, NSURL *b) { return [when(b) compare:when(a)]; }];
    NSMutableString *out = [NSMutableString new];
    for (NSURL *u in [files subarrayWithRange:NSMakeRange(0, MIN(files.count, 15))]) {
        NSData *d = [NSData dataWithContentsOfURL:u];
        const char *nl = d.length ? memchr(d.bytes, '\n', d.length) : NULL;
        if (!nl) continue;
        NSUInteger at = nl - (const char *)d.bytes;
        NSDictionary *h = [NSJSONSerialization JSONObjectWithData:[d subdataWithRange:NSMakeRange(0, at)] options:0 error:NULL];
        NSDictionary *b = [NSJSONSerialization JSONObjectWithData:[d subdataWithRange:NSMakeRange(at, d.length - at)] options:0 error:NULL];
        if (![h isKindOfClass:NSDictionary.class]) continue;
        [out appendFormat:@"%@  %@  type %@", h[@"timestamp"], h[@"app_name"] ?: h[@"name"] ?: @"system", h[@"bug_type"]];
        if ([b isKindOfClass:NSDictionary.class]) {
            NSDictionary *e = b[@"exception"], *x = b[@"termination"];
            if ([e isKindOfClass:NSDictionary.class]) [out appendFormat:@"  %@ %@", e[@"type"], e[@"signal"] ?: @""];
            if ([x isKindOfClass:NSDictionary.class]) [out appendFormat:@"  %@", x[@"indicator"] ?: @""];
            NSArray *threads = b[@"threads"];
            NSUInteger faulting = [b[@"faultingThread"] unsignedIntegerValue];
            if ([threads isKindOfClass:NSArray.class] && faulting < threads.count) {
                NSArray *frames = threads[faulting][@"frames"], *images = b[@"usedImages"];
                for (NSUInteger i = 0; i < MIN(frames.count, 6); i++) {
                    NSUInteger k = [frames[i][@"imageIndex"] unsignedIntegerValue];
                    [out appendFormat:@"\n      %@  %@ + %@", (k < images.count ? images[k][@"name"] : nil) ?: @"?", frames[i][@"symbol"] ?: @"?",
                        frames[i][@"symbolLocation"] ?: frames[i][@"imageOffset"]];
                }
            }
        }
        [out appendString:@"\n"];
    }
    return out;
}

void StatusExport(void (^done)(NSURL *file)) {
    RRefresh();
    NSMutableString *settings = [NSMutableString new];          // 设置要在主线程读
    for (NSString *k in RKeys()) [settings appendFormat:@"%@ = %@\n", k, RGet(k)];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        NSMutableString *r = [NSMutableString new];
        void (^part)(NSString *, NSString *) = ^(NSString *title, NSString *body) { [r appendFormat:@"== %@\n%@\n\n", title, body]; };
        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        Sample s = sample();
        part(@"Refract diagnostic", [NSString stringWithFormat:@"%@\nmacOS %@ on %@\n%@\nboot-args: %@\n%@", NSDate.date,
            NSProcessInfo.processInfo.operatingSystemVersionString, sysctlString("hw.model"), sysctlString("kern.version"),
            sysctlString("kern.bootargs"), output(@[@"/usr/bin/uptime"], 5)]);
        part(@"State", [NSString stringWithFormat:@"memory %.0f / %.0f MB, pressure %d\nswap %.0f / %.0f MB\nGPU %@, %.0f %%\nSoC %.1f C, battery %.1f C, thermal state %ld\nbattery %d %%, health %d %%, %d cycles, %.2f W, external %d",
            s.memUsed / 1048576, s.memTotal / 1048576, s.pressure, s.swapUsed / 1048576, s.swapTotal / 1048576, gpu.name ?: @"none", s.gpu * 100,
            s.soc, s.battery, (long)NSProcessInfo.processInfo.thermalState, s.percent, s.health, s.cycles, s.watts, s.external]);
        part(@"Settings", settings);
        part(@"Storage", output(@[@"/bin/df", @"-h", @"/", @"/System/Volumes/Data"], 5));
        part(@"Memory", output(@[@"/usr/bin/vm_stat"], 5));
        part(@"Largest processes (KB)", output(@[@"/bin/sh", @"-c", @"/bin/ps -axco rss,%cpu,comm | /usr/bin/sort -rn | /usr/bin/head -20"], 10));
        part(@"Refract services", output(@[@"/bin/sh", @"-c", @"/bin/launchctl list | /usr/bin/grep refract"], 5));
        part(@"Recent crash reports", crashes());
        part(@"Refract log, last 10 minutes", tail(output(@[@"/usr/bin/log", @"show", @"--last", @"10m", @"--style", @"compact",
            @"--predicate", @"subsystem BEGINSWITH \"com.refract\""], 20), 200));
        NSDateFormatter *f = [NSDateFormatter new];
        f.locale = [NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"];
        f.dateFormat = @"yyyy-MM-dd-HHmmss";
        // 放个人文件夹顶层：桌面、文稿要先弹窗授权
        NSURL *u = [NSURL fileURLWithPath:[NSHomeDirectory() stringByAppendingFormat:@"/Refract-diagnostic-%@.txt", [f stringFromDate:NSDate.date]]];
        BOOL ok = [StatusScrub(r) writeToURL:u atomically:YES encoding:NSUTF8StringEncoding error:NULL];
        dispatch_async(dispatch_get_main_queue(), ^{ done(ok ? u : nil); });
    });
}
