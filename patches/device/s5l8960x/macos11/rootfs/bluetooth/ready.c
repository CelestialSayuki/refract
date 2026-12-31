// 告诉内核蓝牙芯片的固件已经装好（kc.bluetooth 的 8 号系统调用，只有 root 能调）。内核里没有这一处时报错 78，没有别的影响
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(void) {
    signal(SIGSYS, SIG_IGN);
    if (!syscall(8)) return 0;
    fprintf(stderr, "bluetooth-ready: %s\n", strerror(errno));
    return 1;
}
