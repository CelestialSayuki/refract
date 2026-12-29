/* 16 的 MTLDevice 协议要求 sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:，12.5.8 的 A7 驱动没有。
 * A7 不支持稀疏纹理，返回 0。作为 AGXMetalA7 的依赖加载，构造函数运行时驱动的类已登记。 */
#include <objc/runtime.h>
#include <stdint.h>

typedef struct { uint64_t width, height, depth; } mtl_size;

static mtl_size sparse_tile(id self, SEL cmd, uint64_t type, uint64_t format, uint64_t samples, int64_t page)
{
    return (mtl_size){0, 0, 0};
}

__attribute__((constructor)) static void add_methods(void)
{
    Class device = objc_getClass("AGXA7Device");
    if (device)
        class_addMethod(device, sel_registerName("sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:"),
                        (IMP)sparse_tile, "{?=QQQ}48@0:8Q16Q24Q32q40");
}
