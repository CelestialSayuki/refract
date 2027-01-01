// 把没有加密的 iPad 应用转成 macOS 能打开的样子（Mac Catalyst），装进 /Applications。
//
// 内核是 iPadOS 的，iOS 程序本来就能跑；拦住它的是 LaunchServices：不认 iOS 平台的应用（-10661）。Catalyst 应用和 iPad 应用
// 用同一套 UIKit（/System/iOSSupport），代码不用改，只要：
// 1. 每个 Mach-O 只留 arm64，平台从 iOS 改成 Mac Catalyst（LC_BUILD_VERSION；老的 LC_VERSION_MIN_IPHONEOS 换成它）；
// 2. Info.plist 改成 Mac 的平台，补一个图标；去掉扩展、手表应用；
// 3. 本机签名（ad hoc），带 App Sandbox：和在 iPad 上一样只能动自己的容器，要别的文件由用户在面板里选。
// App Store 下载的应用是加密的（LC_ENCRYPTION_INFO 的 cryptid 不为 0）：不解密，直接说明装不了。
#import "convert.h"
#import <CoreServices/CoreServices.h>
#import <ImageIO/ImageIO.h>
#include <libkern/OSByteOrder.h>
#include <mach-o/fat.h>
#include <mach-o/loader.h>

NSString *const IPAMarker = @"RefractConvertedFromiPad";
enum { V14 = 14 << 16, V15_6 = 15 << 16 | 6 << 8 };        // macOS 12.6 对应的 Catalyst 版本是 15.6；arm64 的 Catalyst 从 14.0 起

static BOOL fail(NSError **error, NSString *why, NSString *detail) {
    if (error) *error = [NSError errorWithDomain:@"RefractiPadApps" code:1 userInfo:@{NSLocalizedDescriptionKey: why, NSDebugDescriptionErrorKey: detail ?: @""}];
    return NO;
}

static int run(NSString *tool, NSArray *args, NSString **said) {
    NSTask *t = [NSTask new];
    NSPipe *p = [NSPipe pipe];
    t.executableURL = [NSURL fileURLWithPath:tool];
    t.arguments = args;
    t.standardOutput = t.standardError = p;
    t.standardInput = NSFileHandle.fileHandleWithNullDevice;
    if (![t launchAndReturnError:NULL]) return -1;
    NSData *d = [p.fileHandleForReading readDataToEndOfFile];
    [t waitUntilExit];
    if (said) *said = [[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding];
    return t.terminationStatus;
}

// ---- Mach-O ----

// data 换成只有 arm64 的一份。不是 Mach-O 返回 0，好了返回 1，没有能用的架构返回 -1
static int thin(NSMutableData *data) {
    if (data.length < sizeof(struct mach_header_64)) return 0;
    uint32_t magic = *(const uint32_t *)data.bytes;
    if (magic == FAT_CIGAM) {
        const struct fat_header *fat = data.bytes;
        const struct fat_arch *arch = (const void *)(fat + 1);
        uint32_t n = OSSwapBigToHostInt32(fat->nfat_arch);
        if (n > 32 || sizeof *fat + n * sizeof *arch > data.length) return 0;        // Java 的 .class 也是这个开头
        for (uint32_t i = 0; i < n; i++) {
            uint32_t at = OSSwapBigToHostInt32(arch[i].offset), size = OSSwapBigToHostInt32(arch[i].size);
            if (OSSwapBigToHostInt32(arch[i].cputype) != CPU_TYPE_ARM64 ||
                (OSSwapBigToHostInt32(arch[i].cpusubtype) & ~CPU_SUBTYPE_MASK) == CPU_SUBTYPE_ARM64E) continue;
            if ((uint64_t)at + size > data.length || size < sizeof(struct mach_header_64)) return -1;
            [data setData:[data subdataWithRange:NSMakeRange(at, size)]];
            return thin(data) == 1 ? 1 : -1;
        }
        return -1;
    }
    if (magic == MH_MAGIC || magic == MH_CIGAM) return -1;       // 32 位
    if (magic != MH_MAGIC_64) return 0;
    const struct mach_header_64 *h = data.bytes;
    return h->cputype == CPU_TYPE_ARM64 && (h->cpusubtype & ~CPU_SUBTYPE_MASK) != CPU_SUBTYPE_ARM64E ? 1 : -1;
}

static uint32_t clamp(uint32_t v, uint32_t lo, uint32_t hi) { return v < lo ? lo : v > hi ? hi : v; }

static BOOL retarget(NSMutableData *data, NSString *name, NSError **error) {
    uint8_t *base = data.mutableBytes;
    struct mach_header_64 *h = (void *)base;
    NSString *damaged = @"This app is damaged.";
    if (sizeof *h + (uint64_t)h->sizeofcmds > data.length) return fail(error, damaged, name);
    uint8_t *end = base + sizeof *h + h->sizeofcmds, *old = NULL;
    uint64_t first = data.length;                               // 第一个节的位置：加载命令能长到这里
    BOOL done = NO;
    uint8_t *at = base + sizeof *h;
    for (uint32_t i = 0; i < h->ncmds; i++) {
        struct load_command *c = (void *)at;
        if (at + sizeof *c > end || c->cmdsize < sizeof *c || at + c->cmdsize > end) return fail(error, damaged, name);
        if (c->cmd == LC_ENCRYPTION_INFO_64 && c->cmdsize >= sizeof(struct encryption_info_command_64) &&
            ((struct encryption_info_command_64 *)c)->cryptid)
            return fail(error, @"This app comes from the App Store and is encrypted, so it cannot be installed here.", name);
        if (c->cmd == LC_SEGMENT_64 && c->cmdsize >= sizeof(struct segment_command_64)) {
            struct segment_command_64 *s = (void *)c;
            struct section_64 *x = (void *)(s + 1);
            if (sizeof *s + (uint64_t)s->nsects * sizeof *x > c->cmdsize) return fail(error, damaged, name);
            for (uint32_t k = 0; k < s->nsects; k++)
                if (x[k].offset && (x[k].flags & SECTION_TYPE) != S_ZEROFILL && x[k].offset < first) first = x[k].offset;
        }
        if (c->cmd == LC_BUILD_VERSION && c->cmdsize >= sizeof(struct build_version_command)) {
            struct build_version_command *b = (void *)c;
            if (b->platform != PLATFORM_IOS && b->platform != PLATFORM_MACCATALYST) return fail(error, @"This app was not made for the iPad.", name);
            if (b->minos > V15_6) return fail(error, @"This app needs a newer iPadOS than macOS 12 can offer.", name);
            b->platform = PLATFORM_MACCATALYST;
            b->minos = clamp(b->minos, V14, V15_6);
            b->sdk = clamp(b->sdk, V14, V15_6);
            done = YES;
        }
        if (c->cmd == LC_VERSION_MIN_IPHONEOS) old = at;
        at += c->cmdsize;
    }
    if (done) return YES;
    if (!old) return fail(error, @"This app was not made for the iPad.", name);
    struct version_min_command *v = (void *)old;
    uint32_t grow = sizeof(struct build_version_command) - v->cmdsize;
    if ((uint64_t)(end - base) + grow > first) return fail(error, @"This app is too old to be converted.", name);
    struct build_version_command b = {LC_BUILD_VERSION, sizeof b, PLATFORM_MACCATALYST, clamp(v->version, V14, V15_6), clamp(v->sdk, V14, V15_6), 0};
    memmove(old + sizeof b, old + v->cmdsize, (size_t)(end - old) - v->cmdsize);
    memcpy(old, &b, sizeof b);
    h->sizeofcmds += grow;
    return YES;
}

// ---- 应用包 ----

static NSURL *find_app(NSURL *root) {
    NSDirectoryEnumerator *e = [NSFileManager.defaultManager enumeratorAtURL:root includingPropertiesForKeys:nil options:0 errorHandler:nil];
    NSURL *best = nil;
    for (NSURL *u in e) {
        if (e.level > 7) [e skipDescendants];
        if (![u.pathExtension.lowercaseString isEqual:@"app"]) continue;
        [e skipDescendants];
        // 链接不算：它可以指向用户已经装好的应用，后面的转换会改到那边去
        if ([[u resourceValuesForKeys:@[NSURLIsSymbolicLinkKey] error:NULL][NSURLIsSymbolicLinkKey] boolValue]) continue;
        if ([NSFileManager.defaultManager fileExistsAtPath:[u URLByAppendingPathComponent:@"Info.plist"].path] &&
            (!best || u.path.length < best.path.length)) best = u;
    }
    return best;
}

// 链接只能指向应用自己里面；返回全部普通文件
static NSArray<NSURL *> *files_in(NSURL *app, NSError **error) {
    NSMutableArray *out = [NSMutableArray new];
    NSString *root = [app.path.stringByResolvingSymlinksInPath stringByAppendingString:@"/"];
    NSArray *keys = @[NSURLIsRegularFileKey, NSURLIsSymbolicLinkKey];
    for (NSURL *u in [NSFileManager.defaultManager enumeratorAtURL:app includingPropertiesForKeys:keys options:0 errorHandler:nil]) {
        NSDictionary *is = [u resourceValuesForKeys:keys error:NULL];
        if ([is[NSURLIsSymbolicLinkKey] boolValue]) {
            if (![u.path.stringByResolvingSymlinksInPath hasPrefix:root]) { fail(error, @"This app is damaged.", u.path); return nil; }
        } else if ([is[NSURLIsRegularFileKey] boolValue]) [out addObject:u];
    }
    return out;
}

static NSString *icon_name(NSDictionary *info) {
    for (NSString *key in @[@"CFBundleIcons~ipad", @"CFBundleIcons"]) {
        NSDictionary *icons = info[key];
        NSDictionary *primary = [icons isKindOfClass:NSDictionary.class] ? icons[@"CFBundlePrimaryIcon"] : nil;
        NSArray *names = [primary isKindOfClass:NSDictionary.class] ? primary[@"CFBundleIconFiles"] : nil;
        if ([names isKindOfClass:NSArray.class] && names.count) return names.lastObject;
    }
    NSArray *old = info[@"CFBundleIconFiles"];
    return [old isKindOfClass:NSArray.class] ? old.lastObject : nil;
}

static BOOL make_icon(NSURL *app, NSDictionary *info) {
    NSString *name = icon_name(info);
    if (![name isKindOfClass:NSString.class] || !name.length) return NO;
    CGImageRef best = NULL;
    for (NSString *file in [NSFileManager.defaultManager contentsOfDirectoryAtPath:app.path error:NULL]) {
        if (![file hasPrefix:name.stringByDeletingPathExtension] || ![file.pathExtension.lowercaseString isEqual:@"png"]) continue;
        CGImageSourceRef s = CGImageSourceCreateWithURL((__bridge CFURLRef)[app URLByAppendingPathComponent:file], NULL);
        CGImageRef i = s ? CGImageSourceCreateImageAtIndex(s, 0, NULL) : NULL;
        if (s) CFRelease(s);
        if (i && (!best || CGImageGetWidth(i) > CGImageGetWidth(best))) { if (best) CGImageRelease(best); best = i; }
        else if (i) CGImageRelease(i);
    }
    if (!best) return NO;
    NSURL *to = [app URLByAppendingPathComponent:@"RefractIcon.icns"];
    size_t sizes[] = {256, 128, 32, 16};
    CGImageDestinationRef out = CGImageDestinationCreateWithURL((__bridge CFURLRef)to, CFSTR("com.apple.icns"), 4, NULL);
    CGColorSpaceRef rgb = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    for (int i = 0; i < 4 && out; i++) {
        double n = sizes[i], pad = n * 0.09, side = n - 2 * pad;               // Mac 图标四周留边、圆角
        CGContextRef c = CGBitmapContextCreate(NULL, sizes[i], sizes[i], 8, 0, rgb, (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
        CGRect box = CGRectMake(pad, pad, side, side);
        CGPathRef round = CGPathCreateWithRoundedRect(box, side * 0.225, side * 0.225, NULL);
        CGContextSetInterpolationQuality(c, kCGInterpolationHigh);
        CGContextAddPath(c, round);
        CGContextClip(c);
        CGContextDrawImage(c, box, best);
        CGImageRef drawn = CGBitmapContextCreateImage(c);
        CGImageDestinationAddImage(out, drawn, NULL);
        CGImageRelease(drawn);
        CGPathRelease(round);
        CGContextRelease(c);
    }
    BOOL ok = out && CGImageDestinationFinalize(out);
    if (out) CFRelease(out);
    CGColorSpaceRelease(rgb);
    CGImageRelease(best);
    return ok;
}

// 原签名里的应用组：应用靠它找共用的目录，丢了有的一打开就退出（如 iSH）。别的权限不沿用
static NSArray<NSString *> *app_groups(NSURL *app) {
    NSTask *t = [NSTask new];
    NSPipe *p = [NSPipe pipe];
    t.executableURL = [NSURL fileURLWithPath:@"/usr/bin/codesign"];
    t.arguments = @[@"-d", @"--entitlements", @"-", @"--xml", app.path];
    t.standardOutput = p;
    t.standardInput = t.standardError = NSFileHandle.fileHandleWithNullDevice;
    if (![t launchAndReturnError:NULL]) return @[];
    NSData *d = [p.fileHandleForReading readDataToEndOfFile];
    [t waitUntilExit];
    NSDictionary *was = d.length ? [NSPropertyListSerialization propertyListWithData:d options:0 format:NULL error:NULL] : nil;
    id groups = [was isKindOfClass:NSDictionary.class] ? was[@"com.apple.security.application-groups"] : nil;
    NSMutableArray *out = [NSMutableArray new];
    if ([groups isKindOfClass:NSArray.class])
        for (id g in groups)        // iOS 的组都以 group. 开头；苹果自己的不给
            if ([g isKindOfClass:NSString.class] && [g hasPrefix:@"group."] && ![g hasPrefix:@"group.com.apple."]) [out addObject:g];
    return out;
}

static BOOL sign(NSURL *app, NSString *main, NSArray<NSURL *> *code, NSArray *groups, NSURL *work, NSError **error) {
    NSMutableDictionary *allowed = [NSMutableDictionary dictionaryWithDictionary:@{@"com.apple.security.app-sandbox": @YES, @"com.apple.security.network.client": @YES,
                              @"com.apple.security.network.server": @YES, @"com.apple.security.files.user-selected.read-write": @YES,
                              @"com.apple.security.files.bookmarks.app-scope": @YES, @"com.apple.security.device.camera": @YES,
                              @"com.apple.security.device.audio-input": @YES, @"com.apple.security.device.bluetooth": @YES,
                              @"com.apple.security.personal-information.photos-library": @YES}];
    if (groups.count) allowed[@"com.apple.security.application-groups"] = groups;
    NSURL *entitlements = [work URLByAppendingPathComponent:@"entitlements.plist"];
    [allowed writeToURL:entitlements error:NULL];
    NSString *said;
    // 先里后外：路径长的在里面
    NSArray *order = [code sortedArrayUsingComparator:^(NSURL *a, NSURL *b) { return [@(b.path.length) compare:@(a.path.length)]; }];
    for (NSURL *u in order) {
        NSURL *folder = u.URLByDeletingLastPathComponent;
        NSURL *target = [folder.pathExtension isEqual:@"framework"] ? folder : u;
        if ([u.path isEqual:[app URLByAppendingPathComponent:main].path]) continue;     // 主程序随整个应用签
        if (run(@"/usr/bin/codesign", @[@"-f", @"-s", @"-", @"--timestamp=none", target.path], &said))
            return fail(error, @"The app could not be signed.", said);
    }
    if (run(@"/usr/bin/codesign", @[@"-f", @"-s", @"-", @"--timestamp=none", @"--entitlements", entitlements.path, app.path], &said) ||
        run(@"/usr/bin/codesign", @[@"--verify", @"--deep", @"--strict", app.path], &said))
        return fail(error, @"The app could not be signed.", said);
    return YES;
}

static BOOL convert(NSURL *app, NSURL *work, NSError **error) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSArray *groups = app_groups(app);          // 先读，下面就把旧签名删了
    for (NSString *extra in @[@"PlugIns", @"Extensions", @"Watch", @"SC_Info", @"_CodeSignature", @"embedded.mobileprovision", @"CodeResources"])
        [fm removeItemAtURL:[app URLByAppendingPathComponent:extra] error:NULL];
    NSURL *plist = [app URLByAppendingPathComponent:@"Info.plist"];
    NSMutableDictionary *info = [NSMutableDictionary dictionaryWithContentsOfURL:plist];
    NSString *main = info[@"CFBundleExecutable"], *identifier = info[@"CFBundleIdentifier"];
    if (![main isKindOfClass:NSString.class] || ![identifier isKindOfClass:NSString.class] || main.lastPathComponent.length != main.length)
        return fail(error, @"This app is damaged.", @"Info.plist");
    NSArray *files = files_in(app, error);
    if (!files) return NO;
    NSMutableArray *code = [NSMutableArray new];
    BOOL seen = NO;
    NSError *problem = nil;                     // 强引用：在自动释放池里建的错误，直接写给 *error 会随池子一起释放
    for (NSURL *u in files) { @autoreleasepool {
        if ([u.URLByDeletingLastPathComponent.lastPathComponent isEqual:@"_CodeSignature"]) { [fm removeItemAtURL:u error:NULL]; continue; }
        NSFileHandle *head = [NSFileHandle fileHandleForReadingFromURL:u error:NULL];
        NSData *start = [head readDataUpToLength:4 error:NULL];
        [head closeFile];
        if (start.length < 4) continue;
        uint32_t magic = *(const uint32_t *)start.bytes;
        if (magic != MH_MAGIC_64 && magic != MH_MAGIC && magic != FAT_CIGAM) continue;
        NSMutableData *data = [NSMutableData dataWithContentsOfURL:u];
        int kind = thin(data);
        if (!kind) continue;
        if (kind < 0) fail(&problem, @"This app is too old: it has no 64-bit version.", u.lastPathComponent);
        else if (retarget(data, u.lastPathComponent, &problem)) [data writeToURL:u options:NSDataWritingAtomic error:&problem];
        if (problem) break;
        [fm setAttributes:@{NSFilePosixPermissions: @0755} ofItemAtPath:u.path error:NULL];
        [code addObject:u];
        seen = seen || [u.path isEqual:[app URLByAppendingPathComponent:main].path];
    } }
    if (problem) {
        if (error) *error = problem;
        return NO;
    }
    if (!seen) return fail(error, @"This app is damaged.", main);
    [info removeObjectsForKeys:@[@"LSRequiresIPhoneOS", @"MinimumOSVersion", @"UIRequiredDeviceCapabilities", @"CFBundleResourceSpecification"]];
    info[@"CFBundleSupportedPlatforms"] = @[@"MacOSX"];
    info[@"DTPlatformName"] = @"macosx";
    info[@"LSMinimumSystemVersion"] = @"12.0";
    info[@"UIDeviceFamily"] = @[@2];
    info[@"CFBundlePackageType"] = @"APPL";
    info[IPAMarker] = @YES;
    if (make_icon(app, info)) info[@"CFBundleIconFile"] = @"RefractIcon";
    NSData *out = [NSPropertyListSerialization dataWithPropertyList:info format:NSPropertyListBinaryFormat_v1_0 options:0 error:error];
    return out && [out writeToURL:plist options:NSDataWritingAtomic error:error] && sign(app, main, code, groups, work, error);
}

NSURL *IPAInstall(NSURL *file, NSURL *folder, void (^step)(NSString *), NSError **error) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSURL *work = [fm URLForDirectory:NSItemReplacementDirectory inDomain:NSUserDomainMask appropriateForURL:folder create:YES error:error];
    if (!work) return nil;
    NSURL *result = nil, *box = [work URLByAppendingPathComponent:@"box"];
    [fm createDirectoryAtURL:box withIntermediateDirectories:YES attributes:nil error:NULL];
    NSString *kind = file.pathExtension.lowercaseString, *said = nil;
    int bad = 0;
    step(@"Unpacking…");
    if ([kind isEqual:@"app"]) bad = run(@"/usr/bin/ditto", @[file.path, [box URLByAppendingPathComponent:file.lastPathComponent].path], &said);
    else if ([kind isEqual:@"deb"]) {
        bad = run(@"/usr/bin/tar", @[@"-xf", file.path, @"-C", box.path], &said);         // libarchive 认得 ar
        for (NSURL *u in [fm contentsOfDirectoryAtURL:box includingPropertiesForKeys:nil options:0 error:NULL])
            if (!bad && [u.lastPathComponent hasPrefix:@"data.tar"]) bad = run(@"/usr/bin/tar", @[@"-xf", u.path, @"-C", box.path], &said);
    } else bad = run(@"/usr/bin/ditto", @[@"-x", @"-k", file.path, box.path], &said);
    NSURL *app = bad ? nil : find_app(box);
    if (bad) fail(error, @"This file could not be opened.", said);
    else if (!app) fail(error, @"There is no iPad app in this file. Tweaks and command-line tools cannot be installed here.", nil);
    else {
        step(@"Converting…");
        if (convert(app, work, error)) {
            step(@"Installing…");
            NSDictionary *info = [NSDictionary dictionaryWithContentsOfURL:[app URLByAppendingPathComponent:@"Info.plist"]];
            NSString *name = info[@"CFBundleDisplayName"] ?: info[@"CFBundleName"];
            if (![name isKindOfClass:NSString.class] || !name.length || [name hasPrefix:@"."]) name = app.lastPathComponent.stringByDeletingPathExtension;
            name = [[name stringByReplacingOccurrencesOfString:@"/" withString:@"-"] stringByReplacingOccurrencesOfString:@":" withString:@"-"];
            NSURL *to = [folder URLByAppendingPathComponent:[name stringByAppendingPathExtension:@"app"]];
            // 同名的不是我们装的同一个应用（如 Mac 版）：不覆盖，另起名字
            for (int n = 1; [fm fileExistsAtPath:to.path]; n++) {
                NSDictionary *was = [NSDictionary dictionaryWithContentsOfURL:[to URLByAppendingPathComponent:@"Info.plist"]];
                if ([was[IPAMarker] boolValue] && [was[@"CFBundleIdentifier"] isEqual:info[@"CFBundleIdentifier"]]) break;
                to = [folder URLByAppendingPathComponent:n == 1 ? [name stringByAppendingString:@" (iPad).app"] : [NSString stringWithFormat:@"%@ (iPad %d).app", name, n]];
            }
            if ([fm fileExistsAtPath:to.path] ? [fm replaceItemAtURL:to withItemAtURL:app backupItemName:nil options:0 resultingItemURL:NULL error:error]
                                              : [fm moveItemAtURL:app toURL:to error:error]) {
                LSRegisterURL((__bridge CFURLRef)to, true);
                result = to;
            }
        }
    }
    [fm removeItemAtURL:work error:NULL];
    return result;
}
