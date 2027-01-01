#import "intel.h"
#include <mach-o/fat.h>
#include <mach-o/loader.h>

// 启动器里写死了这个目录，装在别处它找不到
#define HOME @"/Users/Shared/rb"
static NSString *const launcher = HOME @"/lanceur";
BOOL IntelInstalled(void) {
    NSFileManager *fm = NSFileManager.defaultManager;
    return [fm isExecutableFileAtPath:HOME @"/passerelle"] && [fm isReadableFileAtPath:HOME @"/ipad.env"] && [fm isReadableFileAtPath:launcher];
}

// 有 x86_64、没有任何 arm64 的 Mach-O
static BOOL intelOnly(NSString *path) {
    NSFileHandle *f = [NSFileHandle fileHandleForReadingAtPath:path];
    NSData *d = [f readDataUpToLength:4096 error:NULL];
    [f closeFile];
    if (d.length < sizeof(struct mach_header_64)) return NO;
    const uint32_t *w = d.bytes;
    if (w[0] == MH_MAGIC_64) return w[1] == CPU_TYPE_X86_64;
    if (w[0] != FAT_CIGAM) return NO;
    BOOL intel = NO;
    const struct fat_arch *a = (const struct fat_arch *)(w + 2);
    for (uint32_t i = 0, n = MIN(OSSwapBigToHostInt32(w[1]), 40); i < n; i++) {
        cpu_type_t t = (cpu_type_t)OSSwapBigToHostInt32(a[i].cputype);
        if (t == CPU_TYPE_ARM64) return NO;
        intel |= t == CPU_TYPE_X86_64;
    }
    return intel;
}

// 不用 NSBundle：它按路径缓存，换过程序后读到的还是旧的。CFBundleExecutable 只收单纯的文件名
static NSString *program(NSURL *app) {
    NSDictionary *info = [NSDictionary dictionaryWithContentsOfURL:[app URLByAppendingPathComponent:@"Contents/Info.plist"] error:NULL];
    NSString *x = info[@"CFBundleExecutable"];
    if (![x isKindOfClass:NSString.class] || !x.length || [x containsString:@"/"] || [x hasPrefix:@"."]) return nil;
    return [app.path stringByAppendingFormat:@"/Contents/MacOS/%@", x];
}

IntelState IntelStateOf(NSURL *app) {
    NSString *p = program(app);
    if (!p) return IntelOther;
    if (intelOnly(p)) return IntelFound;             // 先看主程序：应用更新后它又是 Intel 的，旁边留着的是旧版
    return intelOnly([p stringByAppendingString:@".intel"]) ? IntelReady : IntelOther;
}

NSArray<NSURL *> *IntelApps(void) {
    NSMutableArray *found = [NSMutableArray new];
    NSFileManager *fm = NSFileManager.defaultManager;
    for (NSURL *dir in [fm URLsForDirectory:NSApplicationDirectory inDomains:NSLocalDomainMask | NSUserDomainMask])
        for (NSURL *u in [fm contentsOfDirectoryAtURL:dir includingPropertiesForKeys:nil options:NSDirectoryEnumerationSkipsHiddenFiles error:NULL])
            if ([u.pathExtension isEqual:@"app"] && IntelStateOf(u) != IntelOther) [found addObject:u];
    [found sortUsingComparator:^(NSURL *a, NSURL *b) { return [a.lastPathComponent localizedStandardCompare:b.lastPathComponent]; }];
    return found;
}

NSString *IntelPrepare(NSURL *app, BOOL on) {
    NSFileManager *fm = NSFileManager.defaultManager;
    NSString *p = program(app), *kept = [p stringByAppendingString:@".intel"], *fresh = [p stringByAppendingString:@".new"];
    NSString *seal = [app.path stringByAppendingString:@"/Contents/_CodeSignature"], *keptSeal = [seal stringByAppendingString:@".intel"];
    IntelState st = IntelStateOf(app);
    if (st == IntelOther) return @"This app already runs on this iPad.";
    if ((st == IntelReady) == on) return nil;
    if (on) {
        // 先备好新的，最后两步才换；中途失败就回到原样
        [fm removeItemAtPath:fresh error:NULL];
        if (!IntelInstalled() || ![fm copyItemAtPath:launcher toPath:fresh error:NULL]) return @"The app could not be changed.";
        [fm setAttributes:@{NSFilePosixPermissions: @0755} ofItemAtPath:fresh error:NULL];
        [fm removeItemAtPath:kept error:NULL];       // 主程序还是 Intel 的，旁边若有就是更新前留下的
        [fm removeItemAtPath:keptSeal error:NULL];
        if ([fm fileExistsAtPath:seal]) [fm copyItemAtPath:seal toPath:keptSeal error:NULL];
        if (![fm moveItemAtPath:p toPath:kept error:NULL]) { [fm removeItemAtPath:fresh error:NULL]; return @"The app could not be changed."; }
        if (![fm moveItemAtPath:fresh toPath:p error:NULL]) { [fm moveItemAtPath:kept toPath:p error:NULL]; return @"The app could not be changed."; }
    } else {
        if (rename(kept.fileSystemRepresentation, p.fileSystemRepresentation)) return @"The app could not be changed.";
        if ([fm fileExistsAtPath:keptSeal]) {
            [fm removeItemAtPath:seal error:NULL];
            [fm moveItemAtPath:keptSeal toPath:seal error:NULL];
        }
    }
    [fm setAttributes:@{NSFileModificationDate: NSDate.date} ofItemAtPath:app.path error:NULL];   // LaunchServices 看这个时间重读架构
    return nil;
}
