// 12 的 GL 库填 IOAccelNewResourceArgs 时不清零，自己不认识的字段是栈上残留。13 的内核给它们加了含义：
// +0x28 非 0 就走特殊内存、不给用户态映射，IOAccelResourceGetDataBytes 返回空指针（AGXGLDriver 建上下文时 bzero(NULL) 崩溃）。
// 14 又在 +0x38 插了 8 字节，后面的字段都往后挪（IOS14）。
// 13 的 GL 库都是整个结构先清零。这里只补 12 从不写的位置；其余符号由 re-export 走系统的 IOAccelerator。
#include <dlfcn.h>
#include <stdint.h>
#include <string.h>

__attribute__((visibility("default")))
void *IOAccelResourceCreate(void *shared, uint8_t *args, uint32_t size) {
    static void *(*create)(void *, uint8_t *, uint32_t);
    if (!create)
        create = dlsym(dlopen("/System/Library/PrivateFrameworks/IOAccelerator.framework/IOAccelerator", RTLD_NOW),
                       "IOAccelResourceCreate");
    static const struct { uint8_t offset, size; } unset[] = {{0x0e, 2}, {0x28, 0x10}, {0x58, 8}, {0x68, 8}};
    for (unsigned i = 0; i < sizeof unset / sizeof *unset; i++)
        if (unset[i].offset + unset[i].size <= size)
            memset(args + unset[i].offset, 0, unset[i].size);
#ifdef IOS14
    uint8_t moved[0x80] = {0};
    if (size < 0x38 || size > sizeof moved - 8)
        return 0;
    memcpy(moved, args, 0x38);
    memcpy(moved + 0x40, args + 0x38, size - 0x38);
    return create(shared, moved, size + 8);
#else
    return create(shared, args, size);
#endif
}
