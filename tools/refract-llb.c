/*
 * refract-llb：在 ramdisk 上读写 ASP 存储里的 LLB 位置，做法照 12.5.8 restored_external
 * （update_iBoot_ASP_storage）。
 *
 *   refract-llb node <类名>     打印该类服务下块设备的 BSD 名（IOLLBFirmwareDevice → disk2，IOFirmwareDevice → disk1）
 *   refract-llb write <文件>    把文件（一个 img4）写进 LLB 位置：
 *                           ASPStorage 设 ASPSetWritable → 打开节点、关缓存、取块大小
 *                           → 写 img4 + BER 结束标记 00 00，补零到整块 → fsync、关闭
 *                           → sysctl debug.ASPLLB=1 → 重新读回逐字节核对
 */
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <unistd.h>

#define DKIOCGETBLOCKSIZE _IOR('d', 24, uint32_t)    /* iOS SDK 不带 sys/disk.h */

/* iOS SDK 把它标成不可用，但 restored_external 就是调这个导出符号。 */
extern kern_return_t set_property(io_registry_entry_t, CFStringRef, CFTypeRef)
    __asm__("_IORegistryEntrySetCFProperty");

#define LLB_CLASS "IOLLBFirmwareDevice"   /* restored 里叫 EmbeddedDeviceTypeLLBFirmware */

static void die(const char *what) {
    fprintf(stderr, "refract-llb: %s: %s\n", what, errno ? strerror(errno) : "失败");
    exit(1);
}

static int bsd_name(const char *class_name, char *out, size_t size) {
    if (!strncmp(class_name, "/dev/", 5)) {
        if (class_name[5] && strlen(class_name + 5) < size) {
            strcpy(out, class_name + 5);
            return 0;
        }
        fprintf(stderr, "refract-llb: 无效设备路径 %s\n", class_name);
        return -1;
    }
    /* node 和 write 共用此查询。不能把通用 NOR 服务当成 LLB 或固件区。 */
    io_iterator_t it;
    kern_return_t kr = IOServiceGetMatchingServices(MACH_PORT_NULL, IOServiceMatching(class_name), &it);
    if (kr) {
        fprintf(stderr, "refract-llb: %s: IOKit 查询失败 0x%08x\n", class_name, kr);
        return -1;
    }
    int matched = 0, invalid = 0;
    io_service_t service;
    while ((service = IOIteratorNext(it))) {
        matched++;
        CFTypeRef name = IORegistryEntrySearchCFProperty(service, kIOServicePlane, CFSTR("BSD Name"),
                                                         kCFAllocatorDefault, kIORegistryIterateRecursively);
        IOObjectRelease(service);
        if (!name) continue;
        Boolean ok = CFGetTypeID(name) == CFStringGetTypeID() &&
                     CFStringGetCString(name, out, size, kCFStringEncodingUTF8) && out[0];
        CFRelease(name);
        if (ok) {
            IOObjectRelease(it);
            return 0;
        }
        invalid++;
    }
    IOObjectRelease(it);
    fprintf(stderr, "refract-llb: %s: %s\n", class_name,
            !matched ? "未找到匹配的 IOKit 服务" :
            invalid ? "BSD Name 无效或过长" : "服务及其子节点没有 BSD Name");
    return -1;
}

static void set_writable(void) {
    io_iterator_t it;
    if (IOServiceGetMatchingServices(MACH_PORT_NULL, IOServiceMatching("ASPStorage"), &it))
        die("找不到 ASPStorage");
    int count = 0;
    io_service_t service;
    while ((service = IOIteratorNext(it))) {
        kern_return_t kr = set_property(service, CFSTR("ASPSetWritable"), kCFBooleanTrue);
        IOObjectRelease(service);
        if (kr) {
            fprintf(stderr, "refract-llb: ASPSetWritable 失败 0x%08x\n", kr);
            exit(1);
        }
        count++;
    }
    IOObjectRelease(it);
    if (!count) die("ASPStorage 实例为 0");
}

static unsigned char *read_file(const char *path, size_t *size) {
    int fd = open(path, O_RDONLY);
    struct stat st;
    if (fd < 0 || fstat(fd, &st)) die(path);
    unsigned char *data = malloc(st.st_size);
    if (!data || read(fd, data, st.st_size) != st.st_size) die(path);
    close(fd);
    *size = st.st_size;
    return data;
}

int main(int argc, char **argv) {
    char name[64], dev[80];
    if (argc == 3 && !strcmp(argv[1], "node")) {
        if (bsd_name(argv[2], name, sizeof name)) return 1;
        puts(name);
        return 0;
    }
    if (argc != 3 || strcmp(argv[1], "write")) {
        fprintf(stderr, "用法: refract-llb node <类名> | refract-llb write <img4>\n");
        return 2;
    }
    size_t length;
    unsigned char *image = read_file(argv[2], &length);
    if (bsd_name(LLB_CLASS, name, sizeof name)) return 1;
    snprintf(dev, sizeof dev, "/dev/%s", name);

    set_writable();
    int fd = open(dev, O_RDWR);
    if (fd < 0) die(dev);
    if (fcntl(fd, F_NOCACHE, 1)) die("F_NOCACHE");
    uint32_t block = 0;
    if (ioctl(fd, DKIOCGETBLOCKSIZE, &block) || !block) die("DKIOCGETBLOCKSIZE");
    size_t total = (length + 2 + block - 1) / block * block;
    unsigned char *buffer = calloc(1, total);
    if (!buffer) die("calloc");
    memcpy(buffer, image, length);                 /* 其后 00 00 即 BER 结束标记，余下补零 */
    if (write(fd, buffer, total) != (ssize_t)total) die("write");
    if (fsync(fd)) die("fsync");
    close(fd);

    int one = 1;
    if (sysctlbyname("debug.ASPLLB", NULL, NULL, &one, sizeof one)) die("sysctl debug.ASPLLB");

    unsigned char *check = malloc(total);
    fd = open(dev, O_RDONLY);
    if (fd < 0 || !check || fcntl(fd, F_NOCACHE, 1)) die("读回");
    if (read(fd, check, total) != (ssize_t)total) die("读回");
    close(fd);
    if (memcmp(check, buffer, total)) {
        fprintf(stderr, "refract-llb: 读回内容与写入不一致\n");
        return 1;
    }
    printf("%s 已写入 %zu 字节（块 %u，共 %zu）并读回一致\n", dev, length, block, total);
    return 0;
}
