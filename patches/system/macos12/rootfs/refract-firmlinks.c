// 给 macOS 系统卷设 firmlink，或核对 APFS 镜像里预先写好的 firmlink，或去掉它们。
// 用法：refract-firmlinks <系统卷挂载点> [--verify | --clear | --mark]
//       refract-firmlinks --raw <容器原始设备> <卷编号>
//       refract-firmlinks --compare <源> <目标>
//       refract-firmlinks --move <源> <目标>
// 旧版 APFS（iOS 12）没有这个 fsctl：挂着时 --mark，全卸下后 --raw，见 firmlinks_raw.h。
// --verify 只检查已写好的目录标志和目标。
// --clear：去掉已设的 firmlink，变回普通空目录。设着时 ramdisk 里往这些目录写东西一律 EPERM，重跑 patch-rootfs 前要先去掉。
// --compare：源里的每个文件、符号链接在目标里都要有，内容一样；不一样的逐行列到标准输出，返回 1。
// --move：把源里的东西并进目标（同一个卷）。文件和符号链接用 rename 换掉旧的，不用打开旧文件；目标里其余的、已有目录的属主和权限都不动。
//
// APFS 不让 setxattr 直接写 com.apple.fs.firmlink（vnop_setxattr 一律拒），firmlink 还要 inode 上的标志，
// 挂载后设置走 FSIOC_FIRMLINK_CTL：参数 1032 字节 = 目标路径[1024] + 操作(0 = 设置/删除) + 标志
// (0 删除, 1 设置并到卷组的 Data 里校验目标, 其他非 0 = 设置不校验)。要求 root、卷读写挂载、卷 role 已是 System。
// 读 <挂载点>/usr/share/firmlinks（每行"/源路径<TAB>Data 上的目标"），逐项设置后用 getxattr 读回核对
// （J81 ramdisk 实测：设置后 xattr 即为目标路径，重挂仍在）。
#include <errno.h>
#include <fcntl.h>
#include <fts.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/xattr.h>
#include <unistd.h>

#ifndef SF_FIRMLINK
#define SF_FIRMLINK 0x00800000
#endif

#include "firmlinks_raw.h"

// iPhoneOS SDK 没有 <sys/fsctl.h>，libsystem 里照样导出
int fsctl(const char *path, unsigned long request, void *data, unsigned int options);

#define FSIOC_FIRMLINK_CTL 0xC4084A3CUL
#define SET_NO_VALIDATE 2

struct firmlink_ctl {
    char path[1024];
    unsigned int op;
    unsigned int flags;
};

static int same_file(const char *a, const char *b) {
    static char x[65536], y[65536];
    int same = 0, f = open(a, O_RDONLY | O_NOFOLLOW), g = open(b, O_RDONLY | O_NOFOLLOW);
    while (f >= 0 && g >= 0) {
        ssize_t n = read(f, x, sizeof x), got = 0, m = 0;
        while (n > 0 && got < n && (m = read(g, y + got, n - got)) > 0) got += m;
        if (n < 0 || got != n || memcmp(x, y, n)) break;
        if (n == 0) { same = read(g, y, 1) == 0; break; }
    }
    if (f >= 0) close(f);
    if (g >= 0) close(g);
    return same;
}

static int same_link(const char *a, const char *b) {
    char x[1024], y[1024];
    ssize_t n = readlink(a, x, sizeof x), m = readlink(b, y, sizeof y);
    return n >= 0 && n == m && !memcmp(x, y, n);
}

static int compare(char *source, const char *target) {
    char *roots[] = {source, NULL};
    size_t skip = strlen(source);
    int failed = 0;
    FTS *tree = fts_open(roots, FTS_PHYSICAL | FTS_NOCHDIR, NULL);
    if (!tree) { perror(source); return 1; }
    errno = 0;
    for (FTSENT *e; (e = fts_read(tree)); errno = 0) {
        if (e->fts_info == FTS_DP) continue;
        char other[2048];
        struct stat st;
        int ok = (size_t)snprintf(other, sizeof other, "%s%s", target, e->fts_path + skip) < sizeof other;
        if (e->fts_info == FTS_D) ok = ok && lstat(other, &st) == 0 && S_ISDIR(st.st_mode);
        else if (e->fts_info == FTS_F) ok = ok && same_file(e->fts_accpath, other);
        else if (e->fts_info == FTS_SL || e->fts_info == FTS_SLNONE) ok = ok && same_link(e->fts_accpath, other);
        else ok = 0;                                      // 读不了，或者是不该有的类型
        if (!ok) { puts(e->fts_path + skip); failed++; }
    }
    if (errno) { perror(source); failed++; }
    fts_close(tree);
    return failed != 0;
}

static int merge(char *source, const char *target) {
    char *roots[] = {source, NULL};
    size_t skip = strlen(source);
    int failed = 0;
    FTS *tree = fts_open(roots, FTS_PHYSICAL | FTS_NOCHDIR, NULL);
    if (!tree) { perror(source); return 1; }
    errno = 0;
    for (FTSENT *e; (e = fts_read(tree)); errno = 0) {
        if (e->fts_info == FTS_DP) continue;
        char other[2048];
        struct stat st;
        int ok = (size_t)snprintf(other, sizeof other, "%s%s", target, e->fts_path + skip) < sizeof other;
        if (ok && e->fts_info == FTS_D && lstat(other, &st) == 0) {
            // 已有的目录只往里走，属主和权限不动：源目录可能是补丁重跑时随手 mkdir 的（ramdisk 的 umask 是 0，得到 0777）
            ok = S_ISDIR(st.st_mode);
            if (!ok) { errno = ENOTDIR; fts_set(tree, e, FTS_SKIP); }
        } else if (ok) {
            ok = rename(e->fts_path, other) == 0;
            if (e->fts_info == FTS_D) fts_set(tree, e, FTS_SKIP);
        }
        if (!ok) { printf("%s: %s\n", e->fts_path + skip, strerror(errno)); failed++; }
    }
    if (errno) { perror(source); failed++; }
    fts_close(tree);
    return failed != 0;
}

int main(int argc, char **argv) {
    if (argc == 4 && !strcmp(argv[1], "--compare")) return compare(argv[2], argv[3]);
    if (argc == 4 && !strcmp(argv[1], "--move")) return merge(argv[2], argv[3]);
    if (argc == 4 && !strcmp(argv[1], "--raw")) return raw(argv[2], atoi(argv[3]));
    int mark = argc == 3 && !strcmp(argv[2], "--mark");
    int verify = argc == 3 && !strcmp(argv[2], "--verify");
    int clear = argc == 3 && !strcmp(argv[2], "--clear");
    if (argc != 2 && !verify && !clear && !mark) { fprintf(stderr, "usage: %s <system-mount> [--verify | --clear | --mark]\n", argv[0]); return 2; }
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
        if (mark) {
            if (st.st_flags & SF_FIRMLINK || getxattr(path, REAL, NULL, 0, 0, XATTR_NOFOLLOW) > 0) { set++; continue; }    // 上次做过或做到一半
            if (setxattr(path, MARK, dst, strlen(dst) + 1, 0, XATTR_NOFOLLOW) != 0) { perror(line); failed++; } else set++;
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
            clear ? "cleared" : mark ? "marked" : verify ? "verified" : "set", failed);
    return failed ? 1 : 0;
}
