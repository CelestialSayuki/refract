// refract-online：在线更新（core/online.py）在设备上用的小工具，跑在装好的 macOS 里，不碰 ramdisk。
//   hash                    stdin 是 NUL 分隔的路径；每条输出：类型 权限 uid gid 大小 sha256|链接目标\0（没有的是 "-"）
//   blocks 文件 块大小       每块 SHA-256 的前 16 字节，连着输出
//   patch 旧 新 大小         新 = 旧的 APFS 克隆，按 stdin 的 {u64 偏移, u32 长度, 数据}… 改写，再截成给定大小
//   commit|rollback 清单     清单每行：动作\t目标\t新文件\t旧文件备份。replace 换上、create 新建、delete 删除
// commit 先给旧文件建硬链接再改名覆盖：目标任何时候都是完整的旧文件或新文件。两个动作都可以重复执行，中途断了再跑一遍即可。
#include <CommonCrypto/CommonDigest.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/clonefile.h>
#include <sys/stat.h>
#include <unistd.h>

static int fail(const char *what, const char *path) { fprintf(stderr, "%s %s: %s\n", what, path, strerror(errno)); return 1; }

static int full(int fd, void *buffer, size_t length)           // 1 读满，0 正好到头，-1 出错或读到一半
{
    size_t got = 0;
    while (got < length) {
        ssize_t n = read(fd, (char *)buffer + got, length - got);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return n == 0 && got == 0 ? 0 : -1;
        got += (size_t)n;
    }
    return 1;
}

static int hash(void)
{
    static uint8_t buffer[1 << 20];
    char *path = NULL;
    size_t capacity = 0;
    while (getdelim(&path, &capacity, 0, stdin) > 0) {
        struct stat s;
        char text[1025] = "";
        if (lstat(path, &s)) {
            if (errno != ENOENT && errno != ENOTDIR) return fail("lstat", path);
            fwrite("-", 1, 2, stdout);
            continue;
        }
        char kind = S_ISREG(s.st_mode) ? 'f' : S_ISLNK(s.st_mode) ? 'l' : S_ISDIR(s.st_mode) ? 'd' : '?';
        if (kind == 'l') {
            ssize_t n = readlink(path, text, sizeof text - 1);
            if (n < 0) return fail("readlink", path);
            text[n] = 0;
        } else if (kind == 'f') {
            int fd = open(path, O_RDONLY | O_NOFOLLOW);
            if (fd < 0) return fail("open", path);
            CC_SHA256_CTX c;
            CC_SHA256_Init(&c);
            ssize_t n;
            while ((n = read(fd, buffer, sizeof buffer)) > 0) CC_SHA256_Update(&c, buffer, (CC_LONG)n);
            close(fd);
            if (n < 0) return fail("read", path);
            uint8_t digest[32];
            CC_SHA256_Final(digest, &c);
            for (int i = 0; i < 32; i++) snprintf(text + 2 * i, 3, "%02x", digest[i]);
        }
        printf("%c %o %u %u %lld %s", kind, s.st_mode & 07777, s.st_uid, s.st_gid, (long long)s.st_size, text);
        putchar(0);
    }
    free(path);
    return fflush(stdout) ? fail("write", "stdout") : 0;
}

static int blocks(const char *path, size_t size)
{
    int fd = open(path, O_RDONLY), r;
    struct stat s;
    if (fd < 0 || fstat(fd, &s)) return fail("open", path);
    uint8_t *buffer = malloc(size), digest[32];
    for (off_t at = 0; at < s.st_size; at += (off_t)size) {
        size_t n = s.st_size - at < (off_t)size ? (size_t)(s.st_size - at) : size;
        if ((r = full(fd, buffer, n)) != 1) return fail("read", path);
        CC_SHA256(buffer, (CC_LONG)n, digest);
        fwrite(digest, 1, 16, stdout);
    }
    return fflush(stdout) ? fail("write", "stdout") : 0;
}

static int patch(const char *old, const char *new, off_t size)
{
    struct __attribute__((packed)) { uint64_t at; uint32_t length; } head;
    static uint8_t buffer[1 << 20];
    if (unlink(new) && errno != ENOENT) return fail("unlink", new);
    if (clonefile(old, new, 0)) return fail("clonefile", old);
    int fd = open(new, O_RDWR), r;
    if (fd < 0) return fail("open", new);
    while ((r = full(0, &head, sizeof head)) == 1) {
        if (head.length > sizeof buffer || head.at > (uint64_t)size || full(0, buffer, head.length) != 1) { errno = EINVAL; return fail("patch", new); }
        if (pwrite(fd, buffer, head.length, (off_t)head.at) != (ssize_t)head.length) return fail("pwrite", new);
    }
    if (r < 0 || ftruncate(fd, size) || fcntl(fd, F_FULLFSYNC)) return fail("patch", new);
    return close(fd) ? fail("close", new) : 0;
}

// 备份不能用 link()：macOS 的 link() 跟随软链接，存下来的是它指向的文件
static int keep(const char *from, const char *to) { return linkat(AT_FDCWD, from, AT_FDCWD, to, 0) && errno != EEXIST ? fail("link", from) : 0; }

static int apply(const char *list, int back)
{
    FILE *f = fopen(list, "r");
    if (!f) return fail("open", list);
    char *line = NULL, *part[4];
    size_t capacity = 0;
    int done = 0;
    while (getline(&line, &capacity, f) > 0) {
        char *rest = line;
        line[strcspn(line, "\n")] = 0;
        for (int i = 0; i < 4; i++)
            if (!(part[i] = strsep(&rest, "\t"))) { errno = EINVAL; return fail("list", list); }
        const char *action = part[0], *target = part[1], *new = part[2], *old = part[3];
        int create = !strcmp(action, "create"), delete = !strcmp(action, "delete");
        struct stat s;
        if (!back) {
            if (!create && lstat(old, &s) && keep(target, old)) return 1;       // 有备份就是上次做过这一步
            if (delete) {
                if (unlink(target) && errno != ENOENT) return fail("unlink", target);
            } else if (!lstat(new, &s)) {                                       // 没有新文件：上次已经换上
                if (rename(new, target)) return fail("rename", target);
            } else if (lstat(target, &s)) {
                return fail("missing", target);
            }
        } else if (create) {
            if (unlink(target) && errno != ENOENT) return fail("unlink", target);
        } else if (!lstat(old, &s)) {                                           // 没有备份：没换过，或已经还原
            if (rename(old, target)) return fail("rename", target);
        }
        done++;
    }
    fclose(f);
    sync();
    printf("%d\n", done);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "hash")) return hash();
    if (argc == 4 && !strcmp(argv[1], "blocks")) return blocks(argv[2], strtoul(argv[3], NULL, 10));
    if (argc == 5 && !strcmp(argv[1], "patch")) return patch(argv[2], argv[3], strtoll(argv[4], NULL, 10));
    if (argc == 3 && !strcmp(argv[1], "commit")) return apply(argv[2], 0);
    if (argc == 3 && !strcmp(argv[1], "rollback")) return apply(argv[2], 1);
    fprintf(stderr, "refract-online hash | blocks <file> <size> | patch <old> <new> <size> | commit|rollback <list>\n");
    return 2;
}
