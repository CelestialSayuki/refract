/* A7（iPadOS 驱动 AGXA7Device）配 macOS 11.6 的 Metal。
 *
 * 作为 AGXMetalA7 的依赖加载（agx.py 在加载命令末尾追加），构造函数运行时驱动的类已登记、设备还没建。
 *   - llvmVersion：基类回 3802，编译器转接（ios13/rootfs/agx_compiler_shim.c 的 IOS14）要 31001；
 *   - featureProfile：A7 回 0，-[_MTLDevice initLimits] 只认 6..9 和 Mac 的，不认就所有上限为 0。取最低的 6（A12），
 *     A7 做不到的能力再逐项改回 NO；
 *   - 内置/无屏/低功耗/外接：基类按内核配置位和 IORegistry 答，iOS 内核那几位另有含义，直接按实际情况答；
 *   - memoryless 纹理改 private、片上读取答 YES：macOS 的 CoreAnimation 会把 memoryless 附件当片元输入；
 *   - 子分配缓冲 private 改 shared：iOS 内核不给 private 资源映射 CPU 地址，11.6 却会按 CPU 地址清零子块；
 *   - synchronizeResource: 等：统一内存不用同步，基类的实现直接报错；
 *   - newTextureWithBytesNoCopy…：要的父类初始化方法 11.6 没有，回 nil，不让调用方因找不到方法崩溃。
 *   - 空纹理：A7 去读空槽里的旧地址，GPU 挂 3 秒（窗口阴影就卡在这里）；苹果芯片的 Mac 读出来是全 0。
 *     设 nil 时换成 1×1 透明纹理，新建渲染编码器时片元前 16 个槽先垫上。
 *   - 空缓冲：同样会挂（实测阴影着色器缺 2 号或 7 号缓冲即挂），同样垫一块全 0 的。
 *   - 窗口阴影：WindowServer 用 ShadowCompositeFragment 画阴影时 GPU 必挂（实测，参数齐全也挂，原因未明），跳过这一笔，窗口没有阴影。
 *   - 排查用的两个环境变量：REFRACT_AGX_TRACE=1 在 GPU 出错时把该命令缓冲里的编码过程写进日志；
 *     REFRACT_AGX_SKIP=片元函数名,… 代替上面的跳过名单（设为空即恢复阴影）。
 * shortcut: 阴影整个不画；查明挂起原因后去掉默认名单。
 * shortcut: 垫的只有 2D 纹理，着色器要 cube/3D 又没绑时仍可能出错，遇到再按类型各垫一张。
 * shortcut: 只管 Metal；OpenGL、BC 压缩、非均匀线程组的替代做法见 A8X 的 agx_shim.c，要用到时再移过来。 */
#include <CoreFoundation/CFString.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <os/log.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { STORAGE_SHARED = 0, STORAGE_PRIVATE = 2, STORAGE_MEMORYLESS = 3, STORAGE_SHIFT = 4, STORAGE_MASK = 0xf0 };

static BOOL no(id self, SEL cmd) { return NO; }
static BOOL yes(id self, SEL cmd) { return YES; }
static id nil_texture(id self, SEL cmd, void *bytes, uint64_t length, id desc, id deallocator) { return nil; }
static void sync_resource(id self, SEL cmd, id resource) {}
static void sync_texture(id self, SEL cmd, id texture, uint64_t slice, uint64_t level) {}
static uint32_t llvm_version(id self, SEL cmd) { return 31001; }
static uint64_t feature_profile(id self, SEL cmd) { return 6; }
/* Metal 校验用的内部上限；公开的 maxThreadsPerThreadgroup、maxThreadgroupMemoryLength 由驱动自己答 */
static uint64_t threads_total(id self, SEL cmd) { return 512; }
static uint64_t internal_memory(id self, SEL cmd) { return 16384; }

static IMP texture_orig, sub_data_orig;

static id new_texture(id self, SEL cmd, id desc)
{
    if (!desc || ((uint64_t (*)(id, SEL))objc_msgSend)(desc, sel_registerName("storageMode")) != STORAGE_MEMORYLESS)
        return ((id (*)(id, SEL, id))texture_orig)(self, cmd, desc);
    id copy = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy"));
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(copy, sel_registerName("setStorageMode:"), STORAGE_PRIVATE);
    id texture = ((id (*)(id, SEL, id))texture_orig)(self, cmd, copy);
    ((void (*)(id, SEL))objc_msgSend)(copy, sel_registerName("release"));
    return texture;
}

static id sub_data(id self, SEL cmd, uint64_t length, uint64_t options, uint64_t alignment,
                   int16_t *heap, int16_t *index, uint64_t *offset)
{
    if ((options & STORAGE_MASK) >> STORAGE_SHIFT == STORAGE_PRIVATE)
        options = (options & ~(uint64_t)STORAGE_MASK) | STORAGE_SHARED << STORAGE_SHIFT;
    return ((id (*)(id, SEL, uint64_t, uint64_t, uint64_t, int16_t *, int16_t *, uint64_t *))sub_data_orig)
        (self, cmd, length, options, alignment, heap, index, offset);
}

enum { FORMAT_BGRA8 = 80, USAGE_READ = 1, FRAGMENT_SLOTS = 16, MAX_TEXTURES = 128, LOG_LIMIT = 8,
       ZERO_BUFFER = 16384, MAX_BUFFERS = 31, STATUS_ERROR = 5, LOG_CHUNK = 900, LOG_CHUNKS = 12, TRACE_LIMIT = 60000 };
typedef struct { uint64_t location, length; } Range;
typedef struct { uint64_t x, y, z, width, height, depth; } Region;

static uint64_t get(id object, const char *name)
{
    return object ? ((uint64_t (*)(id, SEL))objc_msgSend)(object, sel_registerName(name)) : 0;
}

/* 全进程一张；A7 只有一个设备 */
static id clear_texture(id encoder)
{
    static _Atomic(id) shared;
    id texture = atomic_load(&shared), device;
    if (texture || !(device = (id)get(encoder, "device")))
        return texture;
    id desc = ((id (*)(id, SEL, uint64_t, uint64_t, uint64_t, BOOL))objc_msgSend)((id)objc_getClass("MTLTextureDescriptor"),
        sel_registerName("texture2DDescriptorWithPixelFormat:width:height:mipmapped:"), FORMAT_BGRA8, 1, 1, NO);
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(desc, sel_registerName("setStorageMode:"), STORAGE_SHARED);
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(desc, sel_registerName("setUsage:"), USAGE_READ);
    id made = ((id (*)(id, SEL, id))objc_msgSend)(device, sel_registerName("newTextureWithDescriptor:"), desc);
    if (!made)
        return nil;
    static const uint32_t zero;
    ((void (*)(id, SEL, Region, uint64_t, const void *, uint64_t))objc_msgSend)(made,
        sel_registerName("replaceRegion:mipmapLevel:withBytes:bytesPerRow:"), (Region){0, 0, 0, 1, 1, 1}, 0, &zero, sizeof zero);
    if (atomic_compare_exchange_strong(&shared, &texture, made))
        return made;
    ((void (*)(id, SEL))objc_msgSend)(made, sel_registerName("release"));
    return texture;
}

/* 全进程一块，内容恒为 0（新缓冲由内核清零，着色器只读） */
static id zero_buffer(id encoder)
{
    static _Atomic(id) shared;
    id buffer = atomic_load(&shared), device;
    if (buffer || !(device = (id)get(encoder, "device")))
        return buffer;
    id made = ((id (*)(id, SEL, uint64_t, uint64_t))objc_msgSend)(device, sel_registerName("newBufferWithLength:options:"), ZERO_BUFFER, 0);
    if (!made || atomic_compare_exchange_strong(&shared, &buffer, made))
        return made;
    ((void (*)(id, SEL))objc_msgSend)(made, sel_registerName("release"));
    return buffer;
}

static void log_nil(const char *stage, const char *kind, uint64_t slot)
{
    static _Atomic unsigned count;
    if (atomic_fetch_add(&count, 1) < LOG_LIMIT)
        os_log_error(OS_LOG_DEFAULT, "refract-agx: %{public}s %{public}s %llu is nil", stage, kind, slot);
}

/* 排查：编码过程记在命令缓冲关联的 NSMutableString 里，编码器关联同一个串 */
static BOOL tracing;
static const char *skip_list;
static char TRACE_KEY, NAME_KEY, SKIP_KEY;

#define TRACE(object, format, ...)                                                                     \
    do {                                                                                               \
        id trace_ = tracing ? objc_getAssociatedObject(object, &TRACE_KEY) : nil;                      \
        if (trace_ && get(trace_, "length") < TRACE_LIMIT)                                             \
            ((void (*)(id, SEL, id, ...))objc_msgSend)(trace_, sel_registerName("appendFormat:"),       \
                (id)CFSTR(format), __VA_ARGS__);                                                       \
    } while (0)

static void trace_texture(id self, const char *stage, id t, uint64_t slot)
{
    if (tracing)
        TRACE(self, " %st%llu=%llu:%llux%llu/s%llu%s", stage, slot, get(t, "pixelFormat"), get(t, "width"), get(t, "height"),
              get(t, "storageMode"), get(t, "iosurface") ? "/io" : "");
}

/* 每种编码器一套：单张、成组 */
#define TEXTURE_SETTERS(stage)                                                                        \
    static IMP stage##_one_orig, stage##_many_orig;                                                    \
    static void stage##_one(id self, SEL cmd, id texture, uint64_t slot)                               \
    {                                                                                                  \
        if (!texture) {                                                                                \
            log_nil(#stage, "texture", slot);                                                          \
            texture = clear_texture(self);                                                             \
        }                                                                                              \
        trace_texture(self, #stage, texture, slot);                                                    \
        ((void (*)(id, SEL, id, uint64_t))stage##_one_orig)(self, cmd, texture, slot);                 \
    }                                                                                                  \
    static void stage##_many(id self, SEL cmd, const id *textures, Range range)                        \
    {                                                                                                  \
        id filled[MAX_TEXTURES];                                                                       \
        if (textures && range.length <= MAX_TEXTURES) {                                                \
            for (uint64_t i = 0; i < range.length; i++)                                                \
                filled[i] = textures[i] ? textures[i] : clear_texture(self);                           \
            textures = filled;                                                                         \
        }                                                                                              \
        ((void (*)(id, SEL, const id *, Range))stage##_many_orig)(self, cmd, textures, range);         \
    }
TEXTURE_SETTERS(fragment)
TEXTURE_SETTERS(vertex)
TEXTURE_SETTERS(compute)

#define BUFFER_SETTERS(stage)                                                                          \
    static IMP stage##_buffer_orig, stage##_buffers_orig, stage##_bytes_orig;                          \
    static void stage##_buffer(id self, SEL cmd, id buffer, uint64_t offset, uint64_t slot)            \
    {                                                                                                  \
        if (!buffer) {                                                                                 \
            log_nil(#stage, "buffer", slot);                                                           \
            buffer = zero_buffer(self);                                                                \
            offset = 0;                                                                                \
        }                                                                                              \
        TRACE(self, " " #stage "b%llu=%llu+%llu", slot, get(buffer, "length"), offset);                \
        ((void (*)(id, SEL, id, uint64_t, uint64_t))stage##_buffer_orig)(self, cmd, buffer, offset, slot); \
    }                                                                                                  \
    static void stage##_buffers(id self, SEL cmd, const id *buffers, const uint64_t *offsets, Range range) \
    {                                                                                                  \
        id filled[MAX_BUFFERS];                                                                        \
        uint64_t moved[MAX_BUFFERS];                                                                   \
        if (buffers && offsets && range.length <= MAX_BUFFERS) {                                       \
            for (uint64_t i = 0; i < range.length; i++) {                                              \
                filled[i] = buffers[i] ? buffers[i] : zero_buffer(self);                               \
                moved[i] = buffers[i] ? offsets[i] : 0;                                                \
            }                                                                                          \
            buffers = filled;                                                                          \
            offsets = moved;                                                                           \
        }                                                                                              \
        TRACE(self, " " #stage "b%llu..%llu", range.location, range.location + range.length);          \
        ((void (*)(id, SEL, const id *, const uint64_t *, Range))stage##_buffers_orig)(self, cmd, buffers, offsets, range); \
    }                                                                                                  \
    static void stage##_bytes(id self, SEL cmd, const void *bytes, uint64_t length, uint64_t slot)     \
    {                                                                                                  \
        TRACE(self, " " #stage "b%llu:%llu", slot, length);                                            \
        ((void (*)(id, SEL, const void *, uint64_t, uint64_t))stage##_bytes_orig)(self, cmd, bytes, length, slot); \
    }
BUFFER_SETTERS(fragment)
BUFFER_SETTERS(vertex)
BUFFER_SETTERS(compute)

static IMP pipeline_orig, pipeline_options_orig, set_pipeline_orig, draw_orig, commit_orig;

/* 管线关联片元函数名；在跳过名单里的另打标记 */
static id name_pipeline(id pipeline, id desc)
{
    id name = pipeline ? (id)get((id)get(desc, "fragmentFunction"), "name") : nil;
    if (!name)
        return pipeline;
    objc_setAssociatedObject(pipeline, &NAME_KEY, name, OBJC_ASSOCIATION_COPY);
    const char *text = (const char *)get(name, "UTF8String");
    size_t length = strlen(text);
    for (const char *p = skip_list; p && *p; p += strcspn(p, ","), p += *p == ',')
        if (strcspn(p, ",") == length && !memcmp(p, text, length))
            objc_setAssociatedObject(pipeline, &SKIP_KEY, name, OBJC_ASSOCIATION_COPY);
    return pipeline;
}

static id new_pipeline(id self, SEL cmd, id desc, id *error)
{
    return name_pipeline(((id (*)(id, SEL, id, id *))pipeline_orig)(self, cmd, desc, error), desc);
}

static id new_pipeline_options(id self, SEL cmd, id desc, uint64_t options, id *reflection, id *error)
{
    return name_pipeline(((id (*)(id, SEL, id, uint64_t, id *, id *))pipeline_options_orig)(self, cmd, desc, options, reflection, error), desc);
}

static void set_pipeline(id self, SEL cmd, id pipeline)
{
    TRACE(self, "\n[%@]", objc_getAssociatedObject(pipeline, &NAME_KEY));
    objc_setAssociatedObject(self, &SKIP_KEY, objc_getAssociatedObject(pipeline, &SKIP_KEY), OBJC_ASSOCIATION_RETAIN);
    ((void (*)(id, SEL, id))set_pipeline_orig)(self, cmd, pipeline);
}

static void draw(id self, SEL cmd, uint64_t type, uint64_t start, uint64_t count)
{
    BOOL skip = objc_getAssociatedObject(self, &SKIP_KEY) != nil;
    TRACE(self, " %s%llu@%llu", skip ? "SKIP" : "DRAW", count, start);
    if (!skip)
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t))draw_orig)(self, cmd, type, start, count);
}

static void report(id command_buffer)
{
    static _Atomic unsigned failures;
    unsigned number;
    id trace = objc_getAssociatedObject(command_buffer, &TRACE_KEY);
    if (!trace || get(command_buffer, "status") != STATUS_ERROR || (number = atomic_fetch_add(&failures, 1)) >= LOG_LIMIT)
        return;
    const char *text = (const char *)get(trace, "UTF8String");
    size_t length = strlen(text);
    for (unsigned i = 0; i < LOG_CHUNKS && i * (size_t)LOG_CHUNK < length; i++)
        os_log_error(OS_LOG_DEFAULT, "refract-agx: failed %u.%u %{public}.*s", number, i, LOG_CHUNK, text + i * (size_t)LOG_CHUNK);
}

static void commit(id self, SEL cmd)
{
    if (objc_getAssociatedObject(self, &TRACE_KEY))
        ((void (*)(id, SEL, void (^)(id)))objc_msgSend)(self, sel_registerName("addCompletedHandler:"), ^(id done) { report(done); });
    ((void (*)(id, SEL))commit_orig)(self, cmd);
}

/* 本次编码器写进所属命令缓冲的记录 */
static void trace_encoder(id command_buffer, id encoder, id desc)
{
    id trace = objc_getAssociatedObject(command_buffer, &TRACE_KEY);
    if (!trace) {
        trace = (id)get((id)objc_getClass("NSMutableString"), "string");
        objc_setAssociatedObject(command_buffer, &TRACE_KEY, trace, OBJC_ASSOCIATION_RETAIN);
    }
    objc_setAssociatedObject(encoder, &TRACE_KEY, trace, OBJC_ASSOCIATION_RETAIN);
    id colors = (id)get(desc, "colorAttachments");
    TRACE(encoder, "%s", "\nPASS");
    for (uint64_t i = 0; i < 8; i++) {
        id color = ((id (*)(id, SEL, uint64_t))objc_msgSend)(colors, sel_registerName("objectAtIndexedSubscript:"), i), texture = (id)get(color, "texture");
        if (texture) {
            trace_texture(encoder, "color", texture, i);
            TRACE(encoder, "/l%llu/w%llu", get(color, "loadAction"), get(color, "storeAction"));
        }
    }
}

static IMP render_encoder_orig;

static id render_encoder(id self, SEL cmd, id desc)
{
    id encoder = ((id (*)(id, SEL, id))render_encoder_orig)(self, cmd, desc);
    id texture = encoder ? clear_texture(encoder) : nil, buffer = encoder && fragment_buffer_orig ? zero_buffer(encoder) : nil;
    for (uint64_t slot = 0; slot < FRAGMENT_SLOTS; slot++) {
        if (texture)
            ((void (*)(id, SEL, id, uint64_t))fragment_one_orig)(encoder, sel_registerName("setFragmentTexture:atIndex:"), texture, slot);
        if (buffer)
            ((void (*)(id, SEL, id, uint64_t, uint64_t))fragment_buffer_orig)(encoder, sel_registerName("setFragmentBuffer:offset:atIndex:"), buffer, 0, slot);
    }
    if (encoder && tracing)
        trace_encoder(self, encoder, desc);
    return encoder;
}

/* 驱动或父类已有的方法：照原来的类型编码换掉（只加到本类），返回原实现；没有就不动 */
static IMP override(Class cls, const char *name, IMP imp)
{
    Method m = class_getInstanceMethod(cls, sel_registerName(name));
    IMP orig = m ? method_getImplementation(m) : 0;
    if (m)
        class_replaceMethod(cls, method_getName(m), imp, method_getTypeEncoding(m));
    return orig;
}

/* A7（Apple1 级）没有、_MTLDevice 却会按 A12 档答 YES 的能力 */
static const char *const UNSUPPORTED[] = {
    "supportsFragmentBufferWrites", "supportsRenderTextureWrites",
    "areRasterOrderGroupsSupported", "supportsRasterOrderGroups", "supportsRasterOrderGroupsColorAttachment",
    "supportsTileShaders", "supportsNonSquareTileShaders", "supportsImageBlocks", "supportsImageBlockSampleCoverageControl",
    "supportsQuadGroup", "isQuadDataSharingSupported", "supportsQuadShufflesAndBroadcast",
    "supportsNonUniformThreadgroupSize", "supportsBaseVertexInstanceDrawing", "supportsIndirectDrawAndDispatch",
    "supportsGFXIndirectCommandBuffers", "supportsCMPIndirectCommandBuffers",
    "supportsLayeredRendering", "supportsViewportAndScissorArray",
    "isBCTextureCompressionSupported", "supportsBCTextureCompression", "supports3DBCTextures",
    "supportsPlacementHeaps", "isPlacementHeapSupported", "supportsMemorylessRenderTargets",
    "isHeadless", "isLowPower", "isRemovable", "isSlotted",
};

__attribute__((constructor)) static void refract_agx_shim(void)
{
    Class device = objc_getClass("AGXA7Device"), blit = objc_getClass("AGXA7BlitContext");
    if (!device || !blit)
        return;
    for (unsigned i = 0; i < sizeof UNSUPPORTED / sizeof *UNSUPPORTED; i++)
        override(device, UNSUPPORTED[i], (IMP)no);
    override(device, "isBuiltIn", (IMP)yes);
    override(device, "isFramebufferReadSupported", (IMP)yes);
    override(device, "llvmVersion", (IMP)llvm_version);
    override(device, "featureProfile", (IMP)feature_profile);
    override(device, "maxTotalComputeThreadsPerThreadgroup", (IMP)threads_total);
    override(device, "maxComputeThreadgroupMemory", (IMP)internal_memory);
    override(device, "newTextureWithBytesNoCopy:length:descriptor:deallocator:", (IMP)nil_texture);
    texture_orig = override(device, "newTextureWithDescriptor:", (IMP)new_texture);
    sub_data_orig = override(device, "allocBufferSubDataWithLength:options:alignment:heapIndex:bufferIndex:bufferOffset:", (IMP)sub_data);
    override(blit, "synchronizeResource:", (IMP)sync_resource);
    override(blit, "synchronizeTexture:slice:level:", (IMP)sync_texture);
    Class render = objc_getClass("AGXA7RenderContext"), compute = objc_getClass("AGXA7ComputeContext");
    fragment_one_orig = override(render, "setFragmentTexture:atIndex:", (IMP)fragment_one);
    fragment_many_orig = override(render, "setFragmentTextures:withRange:", (IMP)fragment_many);
    vertex_one_orig = override(render, "setVertexTexture:atIndex:", (IMP)vertex_one);
    vertex_many_orig = override(render, "setVertexTextures:withRange:", (IMP)vertex_many);
    compute_one_orig = override(compute, "setTexture:atIndex:", (IMP)compute_one);
    compute_many_orig = override(compute, "setTextures:withRange:", (IMP)compute_many);
    fragment_buffer_orig = override(render, "setFragmentBuffer:offset:atIndex:", (IMP)fragment_buffer);
    fragment_buffers_orig = override(render, "setFragmentBuffers:offsets:withRange:", (IMP)fragment_buffers);
    vertex_buffer_orig = override(render, "setVertexBuffer:offset:atIndex:", (IMP)vertex_buffer);
    vertex_buffers_orig = override(render, "setVertexBuffers:offsets:withRange:", (IMP)vertex_buffers);
    compute_buffer_orig = override(compute, "setBuffer:offset:atIndex:", (IMP)compute_buffer);
    compute_buffers_orig = override(compute, "setBuffers:offsets:withRange:", (IMP)compute_buffers);
    const char *trace = getenv("REFRACT_AGX_TRACE");
    skip_list = getenv("REFRACT_AGX_SKIP");
    if (!skip_list && !strcmp(getprogname(), "WindowServer"))
        skip_list = "ShadowCompositeFragment";
    tracing = trace && *trace == '1';
    if (tracing || skip_list) {
        fragment_bytes_orig = override(render, "setFragmentBytes:length:atIndex:", (IMP)fragment_bytes);
        vertex_bytes_orig = override(render, "setVertexBytes:length:atIndex:", (IMP)vertex_bytes);
        compute_bytes_orig = override(compute, "setBytes:length:atIndex:", (IMP)compute_bytes);
        pipeline_orig = override(device, "newRenderPipelineStateWithDescriptor:error:", (IMP)new_pipeline);
        pipeline_options_orig = override(device, "newRenderPipelineStateWithDescriptor:options:reflection:error:", (IMP)new_pipeline_options);
        set_pipeline_orig = override(render, "setRenderPipelineState:", (IMP)set_pipeline);
        draw_orig = override(render, "drawPrimitives:vertexStart:vertexCount:", (IMP)draw);
        commit_orig = override(objc_getClass("AGXA7CommandBuffer"), "commit", (IMP)commit);
    }
    if (fragment_one_orig)
        render_encoder_orig = override(objc_getClass("AGXA7CommandBuffer"), "renderCommandEncoderWithDescriptor:", (IMP)render_encoder);
    class_addMethod(device, sel_registerName("isDepth24Stencil8PixelFormatSupported"), (IMP)no, "B16@0:8");
}
