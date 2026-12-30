/* /.vol/<卷号>/<文件号>[/后面的路径] → 真实路径，见 volfs.py。
 * 代替 namei 里从用户态拷路径的那次调用：拷完看一眼开头，是 /.vol/ 就在原缓冲区里换成真实路径。
 * 换不了就照原样再拷一遍，和没有这个补丁时一样（多半是 ENOENT）。 */
#include <stddef.h>
#include <stdint.h>

#define ENOSPC       28
#define ENAMETOOLONG 63
#define MIN_LENGTH   9                                   /* 和 xnu 的 VOLFS_MIN_PATH_LEN 一样，含结尾的 0 */

extern int bcopyinstr(uint64_t from, char *to, size_t room, size_t *copied);
extern void *vfs_context_current(void);
extern int fsgetpath_internal(void *ctx, int volume, uint64_t object, size_t room, char *path, uint32_t options, int *length);

static const char *number(const char *s, uint64_t limit, uint64_t *value)
{
    uint64_t v = 0;
    const char *first = s;
    for (; *s >= '0' && *s <= '9'; s++) {
        uint64_t digit = (uint64_t)(*s - '0');
        if (v > (limit - digit) / 10)
            return 0;
        v = v * 10 + digit;
    }
    *value = v;
    return s == first ? 0 : s;
}

int refract_volfs_copyin(uint64_t from, char *path, size_t room, size_t *copied)
{
    int error = bcopyinstr(from, path, room, copied);
    if (error || *copied < MIN_LENGTH || path[0] != '/' || path[1] != '.' || path[2] != 'v' || path[3] != 'o' ||
        path[4] != 'l' || path[5] != '/')
        return error;

    uint64_t volume, object;
    const char *s = number(path + 6, INT32_MAX, &volume);
    if (!s || !volume || *s != '/')
        return 0;
    while (*s == '/')
        s++;
    if (s[0] == '@' && !s[1]) {                          /* 卷的根目录 */
        object = 2;
        s++;
    } else if (!(s = number(s, UINT64_MAX, &object)) || (*s && *s != '/')) {
        return 0;
    }

    /* 后面的路径先挪到缓冲区末尾，前面腾出来放真实路径 */
    size_t start = (size_t)(s - path), rest = *copied - start, head = room - rest;
    for (size_t i = rest; i-- > 0;)
        path[head + i] = path[start + i];
    int length = 0;
    error = head < 2 ? ENOSPC : fsgetpath_internal(vfs_context_current(), (int)volume, object, head, path, 0, &length);
    if (error == ENOSPC || error == ENAMETOOLONG)
        return ENAMETOOLONG;                             /* namei 会换成 1024 字节的缓冲区再来一次 */
    if (error || length < 2 || (size_t)length > head)
        return bcopyinstr(from, path, room, copied);
    for (size_t i = 0; i < rest; i++)                    /* length 含结尾的 0 */
        path[(size_t)length - 1 + i] = path[head + i];
    *copied = (size_t)length - 1 + rest;
    return 0;
}
