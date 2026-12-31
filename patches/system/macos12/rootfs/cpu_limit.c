// refract-cpu-limit：开机后放开 iBoot 留下的 CPU 降频，见 cpu_limit.py。跑一次就退出。
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>

#define KEY(name) CFSTR("AppleARMPerformanceControllerDVDFactor1-" name)

int main(void) {
    int full = 0x10000;                                // 65536 = 不降频，和 iPadOS 的 thermalmonitord 没有限制时写的一样
    CFNumberRef n = CFNumberCreate(NULL, kCFNumberIntType, &full);
    const void *keys[] = {KEY("slowloop"), KEY("hip"), KEY("upo"), KEY("lpm")}, *values[] = {n, n, n, n};
    CFDictionaryRef limits = CFDictionaryCreate(NULL, keys, values, 4, &kCFTypeDictionaryKeyCallBacks,
                                                &kCFTypeDictionaryValueCallBacks);
    io_service_t pmgr = IOServiceGetMatchingService(MACH_PORT_NULL, IOServiceMatching("ApplePMGR"));
    return !pmgr || IORegistryEntrySetCFProperties(pmgr, limits) != KERN_SUCCESS;
}
