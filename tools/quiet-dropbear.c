// ramdisk 里 /usr/local/bin/dropbear 的包装。ramdisk 没有日志服务，dropbear 每个连接都会让控制台刷一行
// failed lookup；带 -E 就不找日志服务，改写 stderr。stderr 和 SSH 是同一条连接，所以先接到 /dev/null。
// 必须是程序：12.5.8 的 ramdisk 不让执行 shell 脚本（SSH 一连就断，errno 54）。
#include <fcntl.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char *args[32];
    int n = 0, null = open("/dev/null", O_WRONLY);
    if (null >= 0) dup2(null, 2);
    if (null > 2) close(null);
    args[n++] = argv[0];
    args[n++] = "-E";
    for (int i = 1; i < argc && n < 31; i++) args[n++] = argv[i];
    args[n] = 0;
    execv("/usr/local/bin/dropbear.real", args);
    return 127;
}
