// 给已读写挂载的 macOS 系统卷设 firmlink（ramdisk 的 GNU tar 不带扩展属性，IPSW 上的 firmlink 铺卷时丢了）。
// 用法：refract-firmlinks <系统卷挂载点>
//
// APFS 不让 setxattr 直接写 com.apple.fs.firmlink（vnop_setxattr 一律拒），firmlink 还要 inode 上的标志，
// 只能走 FSIOC_FIRMLINK_CTL：参数 1032 字节 = 目标路径[1024] + 操作(0 = 设置/删除) + 标志
// (0 删除, 1 设置并到卷组的 Data 里校验目标, 其他非 0 = 设置不校验)。要求 root、卷读写挂载、卷 role 已是 System。
// 读 <挂载点>/usr/share/firmlinks（每行"/源路径<TAB>Data 上的目标"），逐项设置后用 getxattr 读回核对
// （J81 ramdisk 实测：设置后 xattr 即为目标路径，重挂仍在）。
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/xattr.h>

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
    if (argc != 2) { fprintf(stderr, "usage: %s <system-mount>\n", argv[0]); return 2; }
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
        if (lstat(path, &st) != 0 || !S_ISDIR(st.st_mode)) {
            printf("skip %s (not a directory)\n", line);
            continue;
        }
        struct firmlink_ctl ctl;
        memset(&ctl, 0, sizeof ctl);
        snprintf(ctl.path, sizeof ctl.path, "%s", dst);
        ctl.op = 0;
        ctl.flags = SET_NO_VALIDATE;
        if (fsctl(path, FSIOC_FIRMLINK_CTL, &ctl, 0) != 0) {
            perror(line);
            failed++;
            continue;
        }
        char back[1024] = {0};
        if (getxattr(path, "com.apple.fs.firmlink", back, sizeof back - 1, 0, XATTR_NOFOLLOW) < 0
            || strcmp(back, dst) != 0) {
            printf("%s: 设置后读回不一致（\"%.64s\"）\n", line, back);
            failed++;
            continue;
        }
        set++;
    }
    fclose(f);
    printf("firmlinks: %d set, %d failed\n", set, failed);
    return failed ? 1 : 0;
}
