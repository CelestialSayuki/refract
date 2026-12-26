// 读、改目录的数据保护级别（新建在里面的文件和目录照此继承）。只碰目录，已有文件不动。
//   dprotect get 目录…        每行一个数字
//   dprotect set 级别=目录…
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef F_GETPROTECTIONCLASS
#define F_GETPROTECTIONCLASS 63
#endif
#ifndef F_SETPROTECTIONCLASS
#define F_SETPROTECTIONCLASS 64
#endif

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    int set = !strcmp(argv[1], "set");
    for (int i = 2; i < argc; i++) {
        char *path = argv[i], *rest = path;
        long level = set ? strtol(path, &rest, 10) : 0;
        if (set && (rest == path || *rest != '=')) return 2;
        if (set) path = rest + 1;
        int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
        int r = fd < 0 ? -1 : set ? fcntl(fd, F_SETPROTECTIONCLASS, (int)level) : fcntl(fd, F_GETPROTECTIONCLASS);
        if (r < 0) {
            perror(path);
            return 1;
        }
        if (!set) printf("%d\n", r);
        close(fd);
    }
    return 0;
}
