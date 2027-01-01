// 给 macOS 系统卷设 firmlink，或核对 APFS 镜像里预先写好的 firmlink，或去掉它们。
// 用法：refract-firmlinks <系统卷挂载点> [--verify | --clear]
// 旧版 APFS 没有这个 fsctl。--verify 只检查 System 镜像里预先写好的目录标志和目标。
// --clear：去掉已设的 firmlink，变回普通空目录。设着时 ramdisk 里往这些目录写东西一律 EPERM，重跑 patch-rootfs 前要先去掉。
//
// APFS 不让 setxattr 直接写 com.apple.fs.firmlink（vnop_setxattr 一律拒），firmlink 还要 inode 上的标志，
// 挂载后设置走 FSIOC_FIRMLINK_CTL：参数 1032 字节 = 目标路径[1024] + 操作(0 = 设置/删除) + 标志
// (0 删除, 1 设置并到卷组的 Data 里校验目标, 其他非 0 = 设置不校验)。要求 root、卷读写挂载、卷 role 已是 System。
// 读 <挂载点>/usr/share/firmlinks（每行"/源路径<TAB>Data 上的目标"），逐项设置后用 getxattr 读回核对
// （J81 ramdisk 实测：设置后 xattr 即为目标路径，重挂仍在）。
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/xattr.h>

#ifndef SF_FIRMLINK
#define SF_FIRMLINK 0x00800000
#endif

// iPhoneOS SDK 没有 <sys/fsctl.h>，libsystem 里照样导出
int fsctl(const char *path, unsigned long request, void *data, unsigned int options);

#define FSIOC_FIRMLINK_CTL 0xC4084A3CUL
#define SET_NO_VALIDATE 2

struct firmlink_ctl {
    char path[1024];
    unsigned int op;
    unsigned int flags;
};

int main(int argc, char **argv) {
    int verify = argc == 3 && !strcmp(argv[2], "--verify");
    int clear = argc == 3 && !strcmp(argv[2], "--clear");
    if (argc != 2 && !verify && !clear) { fprintf(stderr, "usage: %s <system-mount> [--verify | --clear]\n", argv[0]); return 2; }
    char list[1024], line[2048];
    snprintf(list, sizeof list, "%s/usr/share/firmlinks", argv[1]);
    FILE *f = fopen(list, "r");
    if (!f) { perror(list); return 1; }
    int failed = 0, set = 0;
    while (fgets(line, sizeof line, f)) {
        char *tab = strchr(line, '\t');
        if (line[0] != '/' || !tab) continue;
        *tab = 0;
        char *dst = tab + 1;
        dst[strcspn(dst, "\r\n")] = 0;
        char path[2048];
        snprintf(path, sizeof path, "%s%s", argv[1], line);
        struct stat st;
        int rc = lstat(path, &st);
        if (rc != 0 || !S_ISDIR(st.st_mode)) {
            if (verify && !(rc != 0 && errno == ENOENT && !strcmp(line, "/AppleInternal"))) {
                fprintf(stderr, "%s: missing firmlink directory\n", line);
                failed++;
                continue;
            }
            printf("skip %s (not a directory)\n", line);
            continue;
        }
        if (clear) {
            if (!(st.st_flags & SF_FIRMLINK)) continue;
            struct firmlink_ctl off;
            memset(&off, 0, sizeof off);                  // 操作 0、标志 0 = 删除
            snprintf(off.path, sizeof off.path, "%s", dst);
            if (fsctl(path, FSIOC_FIRMLINK_CTL, &off, 0) != 0) {
                perror(line);
                failed++;
            } else if (lstat(path, &st) != 0 || (st.st_flags & SF_FIRMLINK)) {
                fprintf(stderr, "%s: still a firmlink\n", line);
                failed++;
            } else {
                set++;
            }
            continue;
        }
        struct firmlink_ctl ctl;
        memset(&ctl, 0, sizeof ctl);
        snprintf(ctl.path, sizeof ctl.path, "%s", dst);
        ctl.op = 0;
        ctl.flags = SET_NO_VALIDATE;
        if (verify && !(st.st_flags & SF_FIRMLINK)) {
            fprintf(stderr, "%s: missing SF_FIRMLINK\n", line);
            failed++;
            continue;
        }
        if (!verify && fsctl(path, FSIOC_FIRMLINK_CTL, &ctl, 0) != 0) {
            perror(line);
            failed++;
            continue;
        }
        char back[1024] = {0};
        ssize_t size = getxattr(path, "com.apple.fs.firmlink", back, sizeof back, 0, XATTR_NOFOLLOW);
        if (size < 0) {
            perror(line);
            failed++;
            continue;
        }
        size_t len = strlen(dst);
        if (!len || ((size_t)size != len && (size_t)size != len + 1) || memcmp(back, dst, size) != 0) {
            fprintf(stderr, "%s: firmlink 目标不一致（\"%.64s\"）\n", line, back);
            failed++;
            continue;
        }
        set++;
    }
    if (ferror(f)) { perror(list); failed++; }
    fclose(f);
    fprintf(failed ? stderr : stdout, "firmlinks: %d %s, %d failed\n", set,
            clear ? "cleared" : verify ? "verified" : "set", failed);
    return failed ? 1 : 0;
}
