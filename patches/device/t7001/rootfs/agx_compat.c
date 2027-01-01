/* 16 的 MTLDevice 协议新增 sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:，15.8.8 的 A8X 驱动没有。
 * 照 AGXMetalA9 的 16 版：换个参数顺序转给 tileSizeWithSparsePageSize:…（A8X 自己有，不支持稀疏纹理，返回 0）。
 * 作为 AGXMetalA8X 的依赖加载，构造函数运行时驱动的类已登记。 */
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdint.h>

typedef struct { uint64_t width, height, depth; } mtl_size;

static mtl_size sparse_tile(id self, SEL cmd, uint64_t type, uint64_t format, uint64_t samples, int64_t page)
{
    return ((mtl_size (*)(id, SEL, int64_t, uint64_t, uint64_t, uint64_t))objc_msgSend)(
        self, sel_registerName("tileSizeWithSparsePageSize:textureType:pixelFormat:sampleCount:"), page, type, format, samples);
}

__attribute__((constructor)) static void add_methods(void)
{
    Class device = objc_getClass("AGXA8XDevice");
    if (device)
        class_addMethod(device, sel_registerName("sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:"),
                        (IMP)sparse_tile, "{?=QQQ}48@0:8Q16Q24Q32q40");
}
