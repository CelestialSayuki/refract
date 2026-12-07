/* refract-bootarg <参数>：kern.bootargs 里有这个参数（整词）时退出码 0，否则 1。
 * 13/14 开机脚本用它判断 refract_safe=1（不依赖 binpack 里有没有 sysctl）。 */
#include <string.h>

int sysctlbyname(const char *, void *, size_t *, void *, size_t);   /* 仓库内最小 SDK 没有 sys/sysctl.h */

int main(int argc, char **argv)
{
    char args[1024];
    size_t size = sizeof(args) - 1;
    if (argc != 2 || sysctlbyname("kern.bootargs", args, &size, NULL, 0)) return 2;
    args[size] = 0;
    size_t length = strlen(argv[1]);
    for (char *at = strstr(args, argv[1]); at; at = strstr(at + 1, argv[1]))
        if ((at == args || at[-1] == ' ') && (at[length] == 0 || at[length] == ' ')) return 0;
    return 1;
}
