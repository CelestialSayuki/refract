// 可擦除存储里钥匙包密钥（locker）的复制、查询、擦除。在 SSH ramdisk 上跑，用法见 patches/lib/keys/bagkey.py。
//   locker iv TAG              打印这把密钥的 IV（不含密钥本身）
//   locker copy FROM TO [new]  把 FROM 的密钥存成 TO 并读回核对；带 new 时 TO 已存在就不动
//   locker free TAG            擦掉；本来就没有也算成功
// 只写、只擦 RS 开头的标签：原机的 BAG1、Dkey、EMF! 一律不碰。
// 每把 0x34 字节：[0,4) 标签，[4,0x14) IV，[0x14,0x34) AES-256 密钥。
// 接口编号与 iOS 12.5.8 / 13.7 的 keybagd 相同：5 读、6 写、7 擦。
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define SIZE 0x34
typedef unsigned int port_t;

static int (*call)(port_t, uint32_t, const uint64_t *, uint32_t, const void *, size_t,
                   uint64_t *, uint32_t *, void *, size_t *);
static port_t conn;

static int tag_of(const char *s, uint32_t *tag) {
    if (strlen(s) != 4) return 0;
    *tag = (uint32_t)(unsigned char)s[0] << 24 | (uint32_t)(unsigned char)s[1] << 16 |
           (uint32_t)(unsigned char)s[2] << 8 | (unsigned char)s[3];
    return 1;
}

static int ours(uint32_t tag) { return tag >> 16 == ('R' << 8 | 'S'); }

static int get(uint32_t tag, unsigned char *out) {
    uint64_t in = tag, scalar = 0;
    uint32_t count = 1;
    size_t size = SIZE;
    uint32_t stored = 0;
    memset(out, 0, SIZE);
    int kr = call(conn, 5, &in, 1, 0, 0, &scalar, &count, out, &size);
    if (kr) return kr;
    memcpy(&stored, out, 4);
    return size == SIZE && stored == tag ? 0 : -1;
}

static int open_storage(void) {
    // ramdisk 里没有 IOKit.framework/IOKit 这个链接，只有实际文件
    void *kit = dlopen("/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit", RTLD_NOW);
    if (!kit) { printf("%s\n", dlerror()); return -1; }
    void *(*matching)(const char *) = (void *(*)(const char *))dlsym(kit, "IOServiceMatching");
    port_t (*find)(port_t, void *) = (port_t (*)(port_t, void *))dlsym(kit, "IOServiceGetMatchingService");
    int (*service_open)(port_t, port_t, uint32_t, port_t *) =
        (int (*)(port_t, port_t, uint32_t, port_t *))dlsym(kit, "IOServiceOpen");
    *(void **)&call = dlsym(kit, "IOConnectCallMethod");
    port_t *self = (port_t *)dlsym(kit, "mach_task_self_");
    if (!matching || !find || !service_open || !call || !self) return -2;
    port_t service = find(0, matching("AppleEffaceableStorage"));
    return service ? service_open(service, *self, 0, &conn) : -3;
}

int main(int argc, char **argv) {
    unsigned char from[SIZE], to[SIZE];
    uint32_t a = 0, b = 0;
    int rc = open_storage();
    if (rc) { printf("open failed 0x%x\n", rc); return 3; }
    if (argc == 3 && !strcmp(argv[1], "iv") && tag_of(argv[2], &a)) {
        rc = get(a, from);
        if (rc) { printf("absent 0x%x\n", rc); return 4; }
        printf("iv ");
        for (int i = 4; i < 0x14; i++) printf("%02x", from[i]);
        printf("\n");
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "free") && tag_of(argv[2], &a) && ours(a)) {
        if (get(a, from)) { printf("ok absent\n"); return 0; }
        uint64_t in = a;
        uint32_t none = 0;
        rc = call(conn, 7, &in, 1, 0, 0, 0, &none, 0, 0);
        if (rc || !get(a, from)) { printf("free failed 0x%x\n", rc); return 5; }
        printf("ok freed\n");
        return 0;
    }
    if (argc >= 4 && !strcmp(argv[1], "copy") && tag_of(argv[2], &a) && tag_of(argv[3], &b) && ours(b) && a != b) {
        if (argc == 5 && !strcmp(argv[4], "new") && !get(b, to)) { printf("ok exists\n"); return 0; }
        rc = get(a, from);
        if (rc) { printf("source absent 0x%x\n", rc); return 4; }
        memcpy(from, &b, 4);
        uint64_t in = b;
        uint32_t none = 0;
        rc = call(conn, 6, &in, 1, from, SIZE, 0, &none, 0, 0);
        if (!rc) rc = get(b, to) || memcmp(from, to, SIZE) ? -1 : 0;
        memset(from, 0, SIZE);
        memset(to, 0, SIZE);
        if (rc) { printf("store failed 0x%x\n", rc); return 6; }
        printf("ok stored\n");
        return 0;
    }
    printf("usage: locker iv TAG | copy FROM TO [new] | free TAG\n");
    return 2;
}
