/* 16 的 MTLDevice 协议要求 sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:，12.5.8 的 A7 驱动没有。
 * A7 不支持稀疏纹理，返回 0。作为 AGXMetalA7 的依赖加载，构造函数运行时驱动的类已登记。
 * 加载预编译管线包（MTLBinaryArchive）先问 targetDeviceArchitecture，12.5.8 的驱动没有这个方法，基类返回 nil 就断言；
 * 17 的窗口服务一启动就加载一份。架构号取自 Metal 的 newArchitectureNameString：applegpu_gx2（A8 是 0x11，g4p）。
 */
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdint.h>

typedef struct { uint64_t width, height, depth; } mtl_size;

static mtl_size sparse_tile(id self, SEL cmd, uint64_t type, uint64_t format, uint64_t samples, int64_t page)
{
    return (mtl_size){0, 0, 0};
}

static id architecture(id self, SEL cmd)
{
    static id value;
    if (!value) {
        id made = ((id (*)(Class, SEL))objc_msgSend)(objc_getClass("MTLTargetDeviceArchitecture"), sel_registerName("new"));
        ((void (*)(id, SEL, uint32_t))objc_msgSend)(made, sel_registerName("setCpuType:"), 0x1000013);
        ((void (*)(id, SEL, uint32_t))objc_msgSend)(made, sel_registerName("setSubType:"), 0x10);
        if (!__sync_bool_compare_and_swap((void **)&value, 0, (void *)made))
            ((void (*)(id, SEL))objc_msgSend)(made, sel_registerName("release"));
    }
    return value;
}

__attribute__((constructor)) static void add_methods(void)
{
    Class device = objc_getClass("AGXA7Device");
    if (!device)
        return;
    class_addMethod(device, sel_registerName("targetDeviceArchitecture"), (IMP)architecture, "@16@0:8");
    class_addMethod(device, sel_registerName("sparseTileSizeWithTextureType:pixelFormat:sampleCount:sparsePageSize:"),
                    (IMP)sparse_tile, "{?=QQQ}48@0:8Q16Q24Q32q40");
}
