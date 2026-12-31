/* A8X（iPadOS 驱动 AGXA8XDevice）补 macOS 才有的 MTLDevice 方法，并改写 A8X 上不安全的用法。
 *
 * 作为 AGXMetalA8X 的依赖加载（ipados.py 在其加载命令末尾追加），构造函数运行时驱动的类已登记，
 * 只给本类和父类都不响应的选择子加实现，不覆盖已有的。返回值按 A8X 的实际情况：内置、非低功耗、
 * 非外接、不支持 D24S8 与 BC 压缩。
 *
 * memoryless 纹理改成 private：CoreAnimation 会把 memoryless 纹理绑成片元输入（Apple Silicon 上走片上读取、
 * 不真正访问），A8X 驱动按普通纹理取它的地址（0），GPU 读到未映射地址，MMU 缺页卡死。
 *
 * isFramebufferReadSupported 改 YES：_MTLDevice 对 A8X 回 NO，QuartzCore 于是把函数常量 fc_framebuffer_fetch 置假、
 * 改走 fc_framebuffer_sample——同一 pass 里把正在渲染的附件当片元纹理读，A8X 上读到旧内存（实测 0，Mac 为 1），
 * 圆角/路径遮罩/离屏合成全错（圆角黑白、圆形按钮发黑）。A8X 实际支持 [[color(n)]] 帧缓冲读取（多附件+混合已实测与 Mac 一致），
 * 必须无条件替换（父类已有实现，不能走 METHODS 表的"没有才加"）。
 *
 * A8X 实测不支持、_MTLDevice 却因 featureProfile 伪装成 A12 而回 YES 的能力，统一改回 NO/真实上限（见 UNSUPPORTED、LIMITS）：
 * 片元写 buffer/texture、raster order group、tile/imageblock、quad/simd、非均匀线程组、baseInstance/indirect/ICB、
 * 分层渲染/多视口、BC 压缩——要么管线创建失败，要么 API 抛 APINotSupported，要么静默不画；回 NO 后调用方走通用路径。
 * 公开上限 maxThreadsPerThreadgroup（每维）/ maxThreadgroupMemoryLength 也收紧到 512 / 16352：16352 取 Apple 公开的
 * A7/A8（iOS GPU family 1/2）表里的线程组内存上限（16 KiB 减去驱动保留的 32 字节）。内部的 maxComputeThreadgroupMemory
 * （LIMITS）仍是 16384，不收紧：Metal 拿它校验管线，改小可能让现在能建的管线失败；按公开值选分块的调用方都 <= 16352。
 * supportsFamily: 不动（QuartzCore 按 Apple3 位挑像素格式，macOS 框架另有按 A12 档走的分支；按调用方区分太脆，
 * 没有上机验证前不改——按 family 选路径的框架仍可能走到 A8X 不支持的路径，靠上面逐项能力查询兜底）。
 * supportsProgrammableBlending 保持 YES（帧缓冲读取靠它）。
 *
 * 子分配缓冲 private 改 shared：iOS 内核不给 private 资源映射 CPU 地址（virtualAddress 为 0），macOS 的
 * -[MTLIOAccelDevice allocBufferSubDataWithLength:...] 却会按 CPU 地址清零子块，写 0+偏移崩溃（毛玻璃背景）。
 *
 * 渲染编码器的 drawPrimitives:…baseInstance: 与 drawIndexedPrimitives:…baseVertex:baseInstance:：A8X（Apple2 级）没有
 * baseVertex/baseInstance，驱动一律抛 APINotSupported；macOS 的 OpenGL（AppleMetalOpenGLRenderer）不看
 * supportsBaseVertexInstanceDrawing，每次画都走这两个方法（参数为 0）。为 0 时改调不带这两个参数的同名方法，结果相同；
 * 非 0 时在第三方程序里平移顶点缓冲偏移来画（见 agx_base_draw.c；Chrome/Electron 的 Graphite 会用到），
 * 只有 baseVertex 时还可以把它加进每个索引（shift_indices），系统程序和自己读 vertex_id 的着色器走这条；
 * 都做不到的仍交给原实现（照旧抛异常，不静默画错）。
 *
 * macOS 的 OpenGL 渲染器按管线反射里的名字找 uniform 缓冲（vs_uniform_buffer、vs_ubo_N……），找不到就不绑。iPadOS 的编译器
 * 把 uniform block 和固定管线的 uniform 缓冲的名字留空，画的时候读到没绑的缓冲，整个命令缓冲以 Invalid Resource 失败、
 * 画面丢掉。见 name_buffers()。
 *
 * canGenerateMipmapLevels 在 iPadOS 上对小纹理答 YES；渲染器随即走 CPU 生成 mipmap，而那条路在 21G115 里只有一句 abort()，
 * glGenerateMipmap 一调就崩。答 NO 后它用 GPU 生成。
 *
 * 多重采样附件推迟决定 store action（描述符里写 MTLStoreActionUnknown，结束前再 setColorStoreAction:）会让 A8X 的 3D 引擎
 * 卡死（firmware-detected lockup，guilty DM 3D），进程被内核拉黑。macOS 的 OpenGL 渲染器总是这样写，所以 4x 抗锯齿的 GL
 * 窗口必卡：Photo Booth 拍照后飞入照片条的动画就是。见 render_encoder()。
 *
 * 计算编码器的 dispatchThreads:threadsPerThreadgroup:（非均匀线程组，Apple4 起才有）在 A8X 上同样抛 APINotSupported；
 * OpenGL 用它转换客户端顶点数组。改用 dispatchThreadgroups:threadsPerThreadgroup:，每一维的线程组大小取
 * "网格大小不超过原线程组大小的最大因数"，线程组正好铺满网格、不多不少（核函数不做越界判断也安全），结果与原调用相同。
 *
 * blit 编码器补 synchronizeResource:/synchronizeTexture:slice:level: 空实现：A8X 驱动照样建出 managed 纹理，
 * CoreImage 渲染完对 managed 纹理调 synchronizeResource:，iOS 驱动没覆盖它，落到 MTLIOAccelBlitCommandEncoder 的
 * "is not supported on this platform" 直接 abort（Setup Assistant 画单选按钮崩）。A8X 统一内存，CPU/GPU 本来一致，无需同步。
 */
#include <objc/message.h>
#include <objc/runtime.h>
#include <pthread.h>
#include <os/lock.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* 驱动的类名前缀，随芯片：A8X 是 AGXA8X（默认），A8 是 AGXA8（ipados.py 给） */
#ifndef AGX_CLASS
#define AGX_CLASS "AGXA8X"
#endif

/* 每次绘制都走的方法：选择子只查一次。sel_registerName 每次都要算哈希、查 dyld 共享缓存里的表（上机实测占 OpenGL 游戏主线程的 2%）。 */
#define SELECTOR(name) ({ \
        static SEL cached_; \
        SEL sel_ = __atomic_load_n(&cached_, __ATOMIC_RELAXED); \
        if (!sel_) { \
            sel_ = sel_registerName(name); \
            __atomic_store_n(&cached_, sel_, __ATOMIC_RELAXED); \
        } \
        sel_; \
    })

#define STORAGE_PRIVATE 2
#define STORAGE_MEMORYLESS 3

typedef struct { uint64_t width, height, depth; } mtl_size;

static IMP new_texture_orig;

static const struct bc_format_s *bc_format_of(id desc);
static id new_texture_bc(id self, SEL cmd, id desc);

static id new_texture(id self, SEL cmd, id desc)
{
    if (bc_format_of(desc))
        return new_texture_bc(self, cmd, desc);
    if (((uint64_t (*)(id, SEL))objc_msgSend)(desc, SELECTOR("storageMode")) != STORAGE_MEMORYLESS)
        return ((id (*)(id, SEL, id))new_texture_orig)(self, cmd, desc);
    id copy = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy"));
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(copy, sel_registerName("setStorageMode:"), STORAGE_PRIVATE);
    id texture = ((id (*)(id, SEL, id))new_texture_orig)(self, cmd, copy);
    ((void (*)(id, SEL))objc_msgSend)(copy, sel_registerName("release"));
    return texture;
}

#define STORAGE_MASK 0xf0
#define STORAGE_SHIFT 4

static IMP sub_data_orig;

static id sub_data(id self, SEL cmd, uint64_t length, uint64_t options, uint64_t alignment,
                   int16_t *heap, int16_t *index, uint64_t *offset)
{
    if (((options & STORAGE_MASK) >> STORAGE_SHIFT) == STORAGE_PRIVATE)
        options &= ~(uint64_t)STORAGE_MASK;               /* MTLStorageModeShared */
    return ((id (*)(id, SEL, uint64_t, uint64_t, uint64_t, int16_t *, int16_t *, uint64_t *))sub_data_orig)
        (self, cmd, length, options, alignment, heap, index, offset);
}

/* baseInstance/baseVertex 为 0 时改走 A8X 支持的方法；原实现按定义它的类记下（子类可能各有一份） */
#define MAX_DRAW_CLASSES 4
static struct { Class cls; IMP draw, indexed; } draw_orig[MAX_DRAW_CLASSES];

/* base 不为 0 时交给原实现。原实现若再调 [super …]，又会进到这里（父类也换了）：按线程记下正在执行哪个类的原实现，
 * 对同一个对象的再次进入从它的父类往上找，相当于 super 派发，不会在父子类之间来回递归。 */
typedef struct { id self; Class cls; } draw_frame;
static __thread draw_frame draw_running[2];

/* 原实现会抛 APINotSupported：用 cleanup 还原（本文件用 -fexceptions 编译，展开时也执行）。否则记录留在原地，
 * 调用方接住异常继续用同一个编码器时，之后的画全被当成重入而悄悄丢掉。 */
typedef struct { int indexed; draw_frame saved; } draw_scope;
static void draw_leave(draw_scope *scope) { draw_running[scope->indexed] = scope->saved; }

static IMP orig_after(id self, int indexed, Class *found)
{
    Class start = draw_running[indexed].self == self && draw_running[indexed].cls
        ? class_getSuperclass(draw_running[indexed].cls) : object_getClass(self);
    for (Class k = start; k; k = class_getSuperclass(k))
        for (unsigned i = 0; i < MAX_DRAW_CLASSES; i++)
            if (draw_orig[i].cls == k && (indexed ? draw_orig[i].indexed : draw_orig[i].draw)) {
                *found = k;
                return indexed ? draw_orig[i].indexed : draw_orig[i].draw;
            }
    *found = 0;
    return 0;
}

#define CALL_ORIG(indexed, type, ...) do { \
        Class k_; IMP f_ = orig_after(self, indexed, &k_); \
        if (!f_) break; \
        __attribute__((cleanup(draw_leave))) draw_scope scope_ = {indexed, draw_running[indexed]}; \
        draw_running[indexed].self = self; draw_running[indexed].cls = k_; \
        ((type)f_)(__VA_ARGS__); \
    } while (0)

static int defines(Class cls, SEL sel)
{
    unsigned n = 0, found = 0;
    Method *list = class_copyMethodList(cls, &n);
    for (unsigned i = 0; i < n && !found; i++)
        found = method_getName(list[i]) == sel;
    free(list);
    return found;
}

#include "agx_bc.c"
#include "agx_base_draw.c"

/* gl_PointCoord 的上下方向。OpenGL 渲染器画 FBO 时 viewport 高度为负，画窗口时为正，两种都打开渲染 pass 描述符的
 * pointCoordYFlipEnabled；macOS 的驱动据此让点精灵在 GL 看来总是正的。iPadOS 的驱动不看它，高度为正时（窗口里）上下颠倒。
 * 这时画点换用另一份管线，它的片元程序把 pluginData 里“原点在左下”那一位取反（由 glvm_relay.c 的 flip_point_coord 实现），
 * 画完换回来。第一次用到才编。只管 OpenGL 的管线；接管 setRenderPipelineState: 也只在 OpenGL 渲染器加载的进程里（见 bc_decodes）。 */
enum { POINT_PRIMITIVE = 0, POINT_ORIGIN_BYTE = 1, POINT_ORIGIN_BIT = 4, POINT_ENCODERS = 8 };
static char point_descriptor_key, point_variant_key;
typedef struct { id encoder, pipeline; int wanted, negative; float viewport[4]; } point_state;     /* pointCoordYFlipEnabled；viewport 高度为负 */
static __thread point_state point_states[POINT_ENCODERS];                         /* GL 的编码器在一个线程上建、用、结束 */
static __thread unsigned point_next;
static IMP point_set_orig[2];

static point_state *point_of(id encoder)
{
    for (unsigned i = 0; i < POINT_ENCODERS; i++)
        if (point_states[i].encoder == encoder)
            return &point_states[i];
    return 0;
}

static void point_start(id encoder, int wanted)                /* 新编码器（地址可能与以前的相同） */
{
    point_state *s = point_of(encoder);
    if (!s)
        s = &point_states[point_next++ % POINT_ENCODERS];
    *s = (point_state){.encoder = encoder, .wanted = wanted};
}

static void point_note(id encoder, id pipeline)
{
    point_state *s = point_of(encoder);
    if (s)
        s->pipeline = pipeline;
}

static void point_set_0(id self, SEL cmd, id pipeline) { point_note(self, pipeline); ((void (*)(id, SEL, id))point_set_orig[0])(self, cmd, pipeline); }
static void point_set_1(id self, SEL cmd, id pipeline) { point_note(self, pipeline); ((void (*)(id, SEL, id))point_set_orig[1])(self, cmd, pipeline); }

/* 平滑线的片元着色器要知道视口在哪，才算得出离中线多远（glvm_relay.c 的 add_coverage）。放在片元缓冲 30 号：
 * GL 渲染器自己最多用到 uniform block 那几格，碰不到它。 */
enum { VIEWPORT_BUFFER = 30, SMOOTH_LINE_BIT = 2, DASHED_LINE_BIT = 4 };       /* 后两个：片元 pluginData 第 0 字节 */
static void share_viewport(point_state *s)
{
    ((void (*)(id, SEL, const void *, uint64_t, uint64_t))objc_msgSend)
        (s->encoder, SELECTOR("setFragmentBytes:length:atIndex:"), s->viewport, sizeof s->viewport, VIEWPORT_BUFFER);
}

/* 管线描述符的副本（+1），片元程序换成 pluginData 第 byte 字节翻转 bits 之后的那一份；做不到返回 0 */
static id with_fragment_state(id desc, unsigned byte, uint8_t bits)
{
    id function = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("fragmentFunction")), copy = 0;
    SEL create = sel_registerName("newFunctionWithPluginData:bitcodeType:");
    id data = function && class_respondsToSelector(object_getClass(function), create)
        ? ((id (*)(id, SEL))objc_msgSend)(((id (*)(id, SEL))objc_msgSend)(function, sel_registerName("pluginData")), sel_registerName("mutableCopy")) : 0;
    if (data && bc_get(data, "length") > byte) {
        ((uint8_t *(*)(id, SEL))objc_msgSend)(data, sel_registerName("mutableBytes"))[byte] ^= bits;
        uint8_t kind = ((uint8_t (*)(id, SEL))objc_msgSend)(function, sel_registerName("bitcodeType"));
        id changed = ((id (*)(id, SEL, id, uint8_t))objc_msgSend)(function, create, data, kind);
        copy = changed ? ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy")) : 0;
        if (copy)
            ((void (*)(id, SEL, id))objc_msgSend)(copy, sel_registerName("setFragmentFunction:"), changed);
        if (changed)
            bc_release(changed);
    }
    if (data)
        bc_release(data);
    return copy;
}

static id point_variant(id pipeline)
{
    id variant = objc_getAssociatedObject(pipeline, &point_variant_key), desc = objc_getAssociatedObject(pipeline, &point_descriptor_key);
    if (variant || !desc)
        return variant;
    id copy = with_fragment_state(desc, POINT_ORIGIN_BYTE, POINT_ORIGIN_BIT);
    if (copy) {
        variant = ((id (*)(id, SEL, id, uint64_t, id *, id *))objc_msgSend)
            (((id (*)(id, SEL))objc_msgSend)(pipeline, sel_registerName("device")),
             sel_registerName("newRenderPipelineStateWithDescriptor:options:reflection:error:"), copy, 0, 0, 0);
        bc_release(copy);
    }
    if (variant) {
        objc_setAssociatedObject(pipeline, &point_variant_key, variant, OBJC_ASSOCIATION_RETAIN);
        bc_release(variant);
    }
    objc_setAssociatedObject(pipeline, &point_descriptor_key, 0, OBJC_ASSOCIATION_RETAIN);    /* 用过了；编不出来也不再试 */
    return variant;
}

/* 需要换管线时换上，返回原来的（画完交给 setRenderPipelineState: 还原） */
static id point_begin(id self, uint64_t type)
{
    point_state *s = type == POINT_PRIMITIVE && bc_tracking ? point_of(self) : 0;
    if (!s || !s->wanted || s->negative)
        return 0;
    id pipeline = s->pipeline;
    id variant = pipeline ? point_variant(pipeline) : 0;
    if (!variant)
        return 0;
    ((void (*)(id, SEL, id))objc_msgSend)(self, SELECTOR("setRenderPipelineState:"), variant);
    return pipeline;
}

static void point_end(id self, id pipeline)
{
    if (pipeline)
        ((void (*)(id, SEL, id))objc_msgSend)(self, SELECTOR("setRenderPipelineState:"), pipeline);
}

static void draw_base(id self, SEL cmd, uint64_t type, uint64_t start, uint64_t count, uint64_t instances, uint64_t base)
{
    vb_state *shifted;
    uint32_t moved;
    id pipeline = point_begin(self, type);
    if (base == 0)
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t))objc_msgSend)
            (self, SELECTOR("drawPrimitives:vertexStart:vertexCount:instanceCount:"), type, start, count, instances);
    else if (vb_shift(self, 0, base, &shifted, &moved)) {
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t))objc_msgSend)
            (self, SELECTOR("drawPrimitives:vertexStart:vertexCount:instanceCount:"), type, start, count, instances);
        vb_restore(self, shifted, moved);
    } else
        CALL_ORIG(0, void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t), self, cmd, type, start, count, instances, base);
    point_end(self, pipeline);
}

/* 新建一个索引缓冲，内容是原索引加 base（+1）；16 位装不下就换成 32 位（改 *index_type）。读不到原索引时返回 0。
 * 索引在编码时由 CPU 读：还没执行完的 glBufferSubData 会叠上去（bc_read_pending），着色器写出来的索引会读到旧值。 */
static id shift_indices(id device, uint64_t type, uint64_t count, uint64_t *index_type, id buffer, uint64_t offset, int64_t base)
{
    enum { LINE_STRIP = 2, TRIANGLE_STRIP = 4 };
    int narrow = *index_type == 0, strip = type == LINE_STRIP || type == TRIANGLE_STRIP, wide = !narrow;
    uint64_t size = narrow ? 2 : 4, length = buffer ? bc_get(buffer, "length") : 0;
    if (!count || offset > length || count > (length - offset) / size)
        return 0;
    uint8_t *data = bc_read_pending(buffer, offset, count * size);
    if (!data)
        return 0;
    const uint16_t *in16 = (const uint16_t *)data;
    const uint32_t *in32 = (const uint32_t *)data;
#define RESTART(i) (strip && (narrow ? in16[i] == UINT16_MAX : in32[i] == UINT32_MAX))      /* 条带的重启标记不动 */
    for (uint64_t i = 0; !wide && i < count; i++)
        wide = !RESTART(i) && (in16[i] + base < 0 || in16[i] + base >= UINT16_MAX);
    id fresh = ((id (*)(id, SEL, uint64_t, uint64_t))objc_msgSend)
        (device, sel_registerName("newBufferWithLength:options:"), count * (wide ? 4 : 2), 0);       /* shared */
    void *out = fresh ? (void *)bc_contents(fresh) : 0;
    for (uint64_t i = 0; out && i < count; i++) {
        uint32_t v = RESTART(i) ? UINT32_MAX : (uint32_t)((narrow ? in16[i] : in32[i]) + base);
        if (wide)
            ((uint32_t *)out)[i] = v;
        else
            ((uint16_t *)out)[i] = (uint16_t)v;
    }
#undef RESTART
    free(data);
    *index_type = wide;
    return fresh;
}

static void draw_indexed_base(id self, SEL cmd, uint64_t type, uint64_t count, uint64_t index_type, id buffer, uint64_t offset,
                              uint64_t instances, int64_t base_vertex, uint64_t base_instance)
{
    vb_state *shifted;
    uint32_t moved;
    id indices, pipeline = point_begin(self, type);
    if (base_vertex == 0 && base_instance == 0)
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))objc_msgSend)
            (self, SELECTOR("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"),
             type, count, index_type, buffer, offset, instances);
    else if (vb_shift(self, base_vertex, base_instance, &shifted, &moved)) {
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))objc_msgSend)
            (self, SELECTOR("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"),
             type, count, index_type, buffer, offset, instances);
        vb_restore(self, shifted, moved);
    } else if ((indices = base_instance ? 0 : shift_indices((id)bc_get(self, "device"), type, count, &index_type, buffer, offset, base_vertex))) {
        /* 命令缓冲不一定持有资源（OpenGL 用的就不持有），等 GPU 用完再放 */
        ((void (*)(id, SEL, void (^)(id)))objc_msgSend)((id)bc_get(self, "commandBuffer"), sel_registerName("addCompletedHandler:"), ^(id done) {
            (void)done;
            bc_release(indices);
        });
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))objc_msgSend)
            (self, SELECTOR("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"),
             type, count, index_type, indices, 0, instances);
    } else
        CALL_ORIG(1, void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t, int64_t, uint64_t),
                  self, cmd, type, count, index_type, buffer, offset, instances, base_vertex, base_instance);
    point_end(self, pipeline);
}


/* 线程组取"网格大小不超过请求值的最大因数"：线程总数精确。质数网格会退化成每组 1 个线程（慢，但正确）：
 * 用 dispatchThreads 的核函数本来就要处理边缘的不满线程组，应按 [[threads_per_threadgroup]] 而不是写死的组大小做组内归约。 */
static uint64_t divisor_at_most(uint64_t n, uint64_t limit)
{
    if (n == 0 || limit == 0)
        return 1;
    for (uint64_t d = limit < n ? limit : n; d > 1; d--)
        if (n % d == 0)
            return d;
    return 1;
}

static void dispatch_threads(id self, SEL cmd, mtl_size threads, mtl_size group)
{
    mtl_size g = {divisor_at_most(threads.width, group.width), divisor_at_most(threads.height, group.height),
                  divisor_at_most(threads.depth, group.depth)};
    mtl_size n = {threads.width / g.width, threads.height / g.height, threads.depth / g.depth};
    ((void (*)(id, SEL, mtl_size, mtl_size))objc_msgSend)(self, SELECTOR("dispatchThreadgroups:threadsPerThreadgroup:"), n, g);
}

static void hook_draws(void)
{
    static const char *const CLASSES[] = {AGX_CLASS "RenderContext", AGX_CLASS "SampledRenderContext"};
    SEL draw = sel_registerName("drawPrimitives:vertexStart:vertexCount:instanceCount:baseInstance:");
    SEL indexed = sel_registerName("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:baseVertex:baseInstance:");
    unsigned used = 0;
    for (unsigned i = 0; i < sizeof CLASSES / sizeof *CLASSES && used < MAX_DRAW_CLASSES; i++) {
        Class cls = objc_getClass(CLASSES[i]);
        if (!cls)
            continue;
        draw_orig[used].cls = cls;
        if (defines(cls, draw)) {                         /* 只换本类自己定义的，继承来的由父类那份处理 */
            Method m = class_getInstanceMethod(cls, draw);
            draw_orig[used].draw = method_getImplementation(m);
            method_setImplementation(m, (IMP)draw_base);
        }
        if (defines(cls, indexed)) {
            Method m = class_getInstanceMethod(cls, indexed);
            draw_orig[used].indexed = method_getImplementation(m);
            method_setImplementation(m, (IMP)draw_indexed_base);
        }
        used++;
    }
    /* 计算编码器：本类定义了 dispatchThreads 的都换掉（不需要原实现） */
    Class device = objc_getClass(AGX_CLASS "Device");
    const char *image = device ? class_getImageName(device) : 0;
    unsigned count = 0;
    const char **names = image ? objc_copyClassNamesForImage(image, &count) : 0;
    SEL threads = sel_registerName("dispatchThreads:threadsPerThreadgroup:");
    for (unsigned i = 0; i < count; i++) {
        Class cls = objc_getClass(names[i]);
        if (cls && defines(cls, threads))
            method_setImplementation(class_getInstanceMethod(cls, threads), (IMP)dispatch_threads);
    }
    free(names);
    Class encoders[MAX_DRAW_CLASSES];
    for (unsigned i = 0; i < used; i++)
        encoders[i] = draw_orig[i].cls;
    vb_install(encoders, used, device);
}

/* 多重采样附件的 Unknown 在建编码器时就改成 Store：保留内容总是对的（DontCare 只是允许丢掉），之后对这些附件的
 * set…StoreAction: 不再转给驱动。带 resolveTexture 的颜色附件见 split_resolve；深度、模板带 resolveTexture 的不动。
 * 位 0–7 是颜色附件，8 深度，9 模板；记在编码器上。 */
enum { STORE_STORE = 1, STORE_UNKNOWN = 4, DEPTH_BIT = 8, STENCIL_BIT = 9 };
typedef struct { uint32_t forced, late, wanted; id pass, buffer; } store_plan;   /* late：以后才说要不要解析；wanted：要解析的；后两个 +1 */
static IMP render_encoder_orig, parallel_encoder_orig;
static struct { IMP color, depth, stencil; } store_orig[MAX_DRAW_CLASSES];
static char store_plan_key;

static id attachment(id desc, unsigned bit)
{
    if (bit >= DEPTH_BIT)
        return ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName(bit == DEPTH_BIT ? "depthAttachment" : "stencilAttachment"));
    id colors = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("colorAttachments"));
    return ((id (*)(id, SEL, uint64_t))objc_msgSend)(colors, sel_registerName("objectAtIndexedSubscript:"), bit);
}

/* 多重采样颜色附件的 StoreAndMultisampleResolve（一趟里既保留样本又解析）要 Apple3（A9）起才有。A8X 上照做，3D 引擎会随机锁死
 * （Guilty DM 3D）：Safari 的 WebGL 一开抗锯齿加阴影就卡 5 秒。拆成两趟，结果相同：原来那趟只保留样本，结束后紧接一趟
 * “载入样本、解析”、不画东西的。建编码器时还是 Unknown、又带 resolveTexture 的也这样拆：先保留样本，等 setColorStoreAction:
 * 说了要解析，才在结束后加那一趟。并行编码器（parallelRenderCommandEncoderWithDescriptor:）同样处理。
 * 分层的 pass 不会走到这里：renderTargetArrayLength 大于 0，Metal 的描述符校验就不让过。 */
enum { LOAD_LOAD = 1, STORE_RESOLVE = 2, STORE_AND_RESOLVE = 3, COLORS = 8 };

static void copy_property(id from, id to, const char *get, const char *set)
{
    uint64_t value = ((uint64_t (*)(id, SEL))objc_msgSend)(from, sel_registerName(get));
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(to, sel_registerName(set), value);
}

/* 返回解析那一趟的描述（autorelease），没有要拆的返回 0；*desc 换成改过的副本（autorelease）。plan 里记下拆了哪些附件 */
static id split_resolve(id *desc, store_plan *plan)
{
    id pass = 0, copy = 0;
    for (uint64_t bit = 0; bit < COLORS; bit++) {
        id from = attachment(*desc, bit);
        id texture = ((id (*)(id, SEL))objc_msgSend)(from, sel_registerName("texture"));
        uint64_t action = ((uint64_t (*)(id, SEL))objc_msgSend)(from, sel_registerName("storeAction"));
        if (!texture || (action != STORE_AND_RESOLVE && action != STORE_UNKNOWN) ||
            ((uint64_t (*)(id, SEL))objc_msgSend)(texture, sel_registerName("sampleCount")) <= 1 ||
            !((id (*)(id, SEL))objc_msgSend)(from, sel_registerName("resolveTexture")))
            continue;
        if (!copy) {
            copy = ((id (*)(id, SEL))objc_msgSend)(((id (*)(id, SEL))objc_msgSend)(*desc, sel_registerName("copy")), sel_registerName("autorelease"));
            pass = ((id (*)(id, SEL))objc_msgSend)((id)objc_getClass("MTLRenderPassDescriptor"), sel_registerName("renderPassDescriptor"));
        }
        id to = attachment(pass, bit);
        static const char *const SAME[][2] = {
            {"texture", "setTexture:"}, {"level", "setLevel:"}, {"slice", "setSlice:"}, {"depthPlane", "setDepthPlane:"},
            {"resolveTexture", "setResolveTexture:"}, {"resolveLevel", "setResolveLevel:"},
            {"resolveSlice", "setResolveSlice:"}, {"resolveDepthPlane", "setResolveDepthPlane:"}};
        for (unsigned i = 0; i < sizeof SAME / sizeof *SAME; i++)
            copy_property(from, to, SAME[i][0], SAME[i][1]);
        ((void (*)(id, SEL, uint64_t))objc_msgSend)(to, sel_registerName("setLoadAction:"), LOAD_LOAD);
        ((void (*)(id, SEL, uint64_t))objc_msgSend)(to, sel_registerName("setStoreAction:"), STORE_RESOLVE);
        id kept = attachment(copy, bit);
        ((void (*)(id, SEL, uint64_t))objc_msgSend)(kept, sel_registerName("setStoreAction:"), STORE_STORE);
        ((void (*)(id, SEL, id))objc_msgSend)(kept, sel_registerName("setResolveTexture:"), 0);
        if (action == STORE_UNKNOWN) {
            plan->forced |= 1u << bit;
            plan->late |= 1u << bit;
        } else
            plan->wanted |= 1u << bit;
    }
    if (copy)
        *desc = copy;
    return pass;
}

static id open_pass(id self, SEL cmd, id *desc, IMP orig)
{
    store_plan plan = {0};
    id resolve = *desc ? split_resolve(desc, &plan) : 0;
    id copy = 0;
    for (unsigned bit = 0; *desc && bit <= STENCIL_BIT; bit++) {
        id a = attachment(*desc, bit);
        if (((uint64_t (*)(id, SEL))objc_msgSend)(a, sel_registerName("storeAction")) != STORE_UNKNOWN)
            continue;
        id texture = ((id (*)(id, SEL))objc_msgSend)(a, sel_registerName("texture"));
        if (!texture || ((uint64_t (*)(id, SEL))objc_msgSend)(texture, sel_registerName("sampleCount")) <= 1 ||
            ((id (*)(id, SEL))objc_msgSend)(a, sel_registerName("resolveTexture")))
            continue;
        if (!copy)                                        /* 不改调用方的描述符：它可能拿去画下一帧 */
            copy = ((id (*)(id, SEL))objc_msgSend)(*desc, sel_registerName("copy"));
        ((void (*)(id, SEL, uint64_t))objc_msgSend)(attachment(copy, bit), sel_registerName("setStoreAction:"), STORE_STORE);
        plan.forced |= 1u << bit;
    }
    id encoder = ((id (*)(id, SEL, id))orig)(self, cmd, copy ? copy : *desc);
    if (copy)
        ((void (*)(id, SEL))objc_msgSend)(copy, sel_registerName("release"));
    if (encoder && (resolve || plan.forced)) {
        if (resolve) {
            plan.pass = ((id (*)(id, SEL))objc_msgSend)(resolve, sel_registerName("retain"));
            plan.buffer = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("retain"));
        }
        id data = ((id (*)(id, SEL, const void *, uint64_t))objc_msgSend)((id)objc_getClass("NSMutableData"),
                                                                          sel_registerName("dataWithBytes:length:"), &plan, sizeof plan);
        objc_setAssociatedObject(encoder, &store_plan_key, data, OBJC_ASSOCIATION_RETAIN);
    }
    return encoder;
}

static id render_encoder(id self, SEL cmd, id desc)
{
    id encoder = open_pass(self, cmd, &desc, render_encoder_orig);
    if (encoder && bc_tracking && desc && class_respondsToSelector(object_getClass(desc), sel_registerName("pointCoordYFlipEnabled"))) {
        point_start(encoder, ((BOOL (*)(id, SEL))objc_msgSend)(desc, sel_registerName("pointCoordYFlipEnabled")));
        share_viewport(point_of(encoder));                    /* 设视口之前也不能空着：着色器读没绑的缓冲，整个命令缓冲作废 */
    }
    return encoder;
}

static id parallel_encoder(id self, SEL cmd, id desc) { return open_pass(self, cmd, &desc, parallel_encoder_orig); }

static store_plan *plan_of(id encoder)
{
    id data = objc_getAssociatedObject(encoder, &store_plan_key);
    return data ? ((store_plan *(*)(id, SEL))objc_msgSend)(data, SELECTOR("mutableBytes")) : 0;
}

/* 返回 1：这个附件在建编码器时已经定了，不转给驱动 */
static int store_forced(id encoder, uint64_t bit, uint64_t action)
{
    store_plan *plan = bit <= STENCIL_BIT ? plan_of(encoder) : 0;
    if (!plan || !(plan->forced >> bit & 1))
        return 0;
    if (plan->late >> bit & 1)
        plan->wanted = action == STORE_RESOLVE || action == STORE_AND_RESOLVE ? plan->wanted | 1u << bit : plan->wanted & ~(1u << bit);
    return 1;
}

/* 每个编码器类各一份：子类里 [super …] 进父类那份时用的是父类自己的原实现 */
#define STORE_HOOKS(N) \
static void color_store_##N(id self, SEL cmd, uint64_t action, uint64_t index) \
{ \
    if (!store_forced(self, index, action)) \
        ((void (*)(id, SEL, uint64_t, uint64_t))store_orig[N].color)(self, cmd, action, index); \
} \
static void depth_store_##N(id self, SEL cmd, uint64_t action) \
{ \
    if (!store_forced(self, DEPTH_BIT, action)) \
        ((void (*)(id, SEL, uint64_t))store_orig[N].depth)(self, cmd, action); \
} \
static void stencil_store_##N(id self, SEL cmd, uint64_t action) \
{ \
    if (!store_forced(self, STENCIL_BIT, action)) \
        ((void (*)(id, SEL, uint64_t))store_orig[N].stencil)(self, cmd, action); \
}
STORE_HOOKS(0)
STORE_HOOKS(1)
STORE_HOOKS(2)

static IMP end_orig[3];
static void end_encoding(id self, SEL cmd, IMP orig)
{
    store_plan *found = plan_of(self), plan = found ? *found : (store_plan){0};
    if (plan.pass)                                /* 先取下来：子类的 endEncoding 里再调父类的，不会重复 */
        found->pass = found->buffer = 0;
    ((void (*)(id, SEL))orig)(self, cmd);
    if (!plan.pass)
        return;
    for (uint64_t bit = 0; bit < COLORS; bit++)
        if ((plan.late & ~plan.wanted) >> bit & 1) {      /* 最后没要解析 */
            ((void (*)(id, SEL, id))objc_msgSend)(attachment(plan.pass, bit), sel_registerName("setTexture:"), 0);
            ((void (*)(id, SEL, id))objc_msgSend)(attachment(plan.pass, bit), sel_registerName("setResolveTexture:"), 0);
        }
    if (plan.wanted) {
        id encoder = ((id (*)(id, SEL, id))render_encoder_orig)(plan.buffer, sel_registerName("renderCommandEncoderWithDescriptor:"), plan.pass);
        ((void (*)(id, SEL))objc_msgSend)(encoder, sel_registerName("endEncoding"));
    }
    ((void (*)(id, SEL))objc_msgSend)(plan.pass, sel_registerName("release"));
    ((void (*)(id, SEL))objc_msgSend)(plan.buffer, sel_registerName("release"));
}
static void end_encoding_0(id self, SEL cmd) { end_encoding(self, cmd, end_orig[0]); }
static void end_encoding_1(id self, SEL cmd) { end_encoding(self, cmd, end_orig[1]); }
static void end_encoding_2(id self, SEL cmd) { end_encoding(self, cmd, end_orig[2]); }

/* 反射里没有名字的缓冲参数，对照同一程序在 Mac 上的反射得出：
 *   - GLSL 程序：普通 uniform 的缓冲有名字（vs_uniform_buffer / fs_uniform_buffer），没名字的是 uniform block，次序与渲染器的
 *     编号一致。顶点从 18 起（前 2 个是渲染器自己的，再 16 个留给顶点属性），片元从 2 起；
 *   - 固定管线和 ARB 汇编程序：普通 uniform（矩阵、光照、程序参数）的缓冲本身没有名字，固定在 12。不补上的话，旧式 OpenGL 一用
 *     矩阵就什么都画不出来。
 * 只管 OpenGL 的管线：普通 Metal 程序的参数都有名字，也不按名字找。 */
enum { VS_UBO_BASE = 18, FS_UBO_BASE = 2, LEGACY_UNIFORMS = 12, ARGUMENT_BUFFER = 0 };
static IMP pipeline_reflection_orig;

static const char *argument_name(id argument)
{
    id name = ((id (*)(id, SEL))objc_msgSend)(argument, sel_registerName("name"));
    const char *text = name ? ((const char *(*)(id, SEL))objc_msgSend)(name, sel_registerName("UTF8String")) : 0;
    return text ? text : "";
}

static void name_buffers(id arguments, uint64_t base, const char *stage)
{
    uint64_t count = arguments ? ((uint64_t (*)(id, SEL))objc_msgSend)(arguments, sel_registerName("count")) : 0;
    char text[32];
    int glsl = 0;
    snprintf(text, sizeof text, "%s_uniform_buffer", stage);
    for (uint64_t i = 0; i < count && !glsl; i++)
        glsl = !strcmp(argument_name(((id (*)(id, SEL, uint64_t))objc_msgSend)(arguments, sel_registerName("objectAtIndex:"), i)), text);
    for (uint64_t i = 0; i < count; i++) {
        id argument = ((id (*)(id, SEL, uint64_t))objc_msgSend)(arguments, sel_registerName("objectAtIndex:"), i);
        uint64_t index = ((uint64_t (*)(id, SEL))objc_msgSend)(argument, sel_registerName("index"));
        if (((uint64_t (*)(id, SEL))objc_msgSend)(argument, sel_registerName("type")) != ARGUMENT_BUFFER ||
            *argument_name(argument) || (glsl ? index < base : index != LEGACY_UNIFORMS))
            continue;
        Ivar ivar = class_getInstanceVariable(object_getClass(argument), "_name");
        if (!ivar)
            return;
        if (glsl)
            snprintf(text, sizeof text, "%s_ubo_%u", stage, (unsigned)(index - base));
        id old = object_getIvar(argument, ivar);
        id fixed = ((id (*)(id, SEL, const char *))objc_msgSend)
            (((id (*)(id, SEL))objc_msgSend)((id)objc_getClass("NSString"), sel_registerName("alloc")),
             sel_registerName("initWithUTF8String:"), text);     /* +1 归这个 ivar，参数对象释放时一起放掉 */
        object_setIvar(argument, ivar, fixed);
        ((void (*)(id, SEL))objc_msgSend)(old, sel_registerName("release"));
    }
}

static id pipeline_reflection(id self, SEL cmd, id desc, uint64_t options, id *reflection, id *error)
{
    id pipeline = ((id (*)(id, SEL, id, uint64_t, id *, id *))pipeline_reflection_orig)(self, cmd, desc, options, reflection, error);
    SEL gl = sel_registerName("openGLModeEnabled");
    int opengl = desc && class_respondsToSelector(object_getClass(desc), gl) && ((BOOL (*)(id, SEL))objc_msgSend)(desc, gl);
    if (!pipeline && opengl) {
        /* 平滑线、虚线的片元程序要顶点程序多给一项（glvm_relay.c）。顶点程序万一没有，接不上：当普通的线画 */
        id function = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("fragmentFunction"));
        id data = function && class_respondsToSelector(object_getClass(function), sel_registerName("pluginData"))
            ? ((id (*)(id, SEL))objc_msgSend)(function, sel_registerName("pluginData")) : 0;
        uint8_t bits = data && bc_get(data, "length") ? *((const uint8_t *(*)(id, SEL))objc_msgSend)(data, sel_registerName("bytes")) : 0;
        if ((bits &= SMOOTH_LINE_BIT | DASHED_LINE_BIT)) {
            id copy = with_fragment_state(desc, 0, bits);
            if (copy) {
                pipeline = pipeline_reflection(self, cmd, copy, options, reflection, error);          /* 位已清掉，只会递归一层 */
                bc_release(copy);
                if (pipeline && error)
                    *error = 0;
            }
            return pipeline;
        }
    }
    if (pipeline && opengl && reflection && *reflection) {
        id kept = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy"));       /* 给 point_variant 用 */
        objc_setAssociatedObject(pipeline, &point_descriptor_key, kept, OBJC_ASSOCIATION_RETAIN);
        bc_release(kept);
        name_buffers(((id (*)(id, SEL))objc_msgSend)(*reflection, sel_registerName("vertexArguments")), VS_UBO_BASE, "vs");
        name_buffers(((id (*)(id, SEL))objc_msgSend)(*reflection, sel_registerName("fragmentArguments")), FS_UBO_BASE, "fs");
    }
    return pipeline;
}

static void hook_method(Class cls, const char *name, IMP imp, IMP *orig)
{
    SEL sel = sel_registerName(name);
    if (!defines(cls, sel))
        return;
    Method m = class_getInstanceMethod(cls, sel);
    *orig = method_getImplementation(m);
    method_setImplementation(m, imp);
}

static void point_install(void)
{
    static const char *const CLASSES[] = {AGX_CLASS "RenderContext", AGX_CLASS "SampledRenderContext"};
    const IMP hooks[] = {(IMP)point_set_0, (IMP)point_set_1};
    for (unsigned i = 0; i < 2; i++) {
        Class cls = objc_getClass(CLASSES[i]);
        if (cls)
            hook_method(cls, "setRenderPipelineState:", hooks[i], &point_set_orig[i]);
    }
}

static void hook_store_actions(void)
{
    static const char *const CLASSES[] = {AGX_CLASS "RenderContext", AGX_CLASS "SampledRenderContext", AGX_CLASS "ThreadedRenderPass"};
    static const char *const NAMES[] = {"setColorStoreAction:atIndex:", "setDepthStoreAction:", "setStencilStoreAction:", "endEncoding"};
    const IMP hooks[][4] = {{(IMP)color_store_0, (IMP)depth_store_0, (IMP)stencil_store_0, (IMP)end_encoding_0},
                            {(IMP)color_store_1, (IMP)depth_store_1, (IMP)stencil_store_1, (IMP)end_encoding_1},
                            {(IMP)color_store_2, (IMP)depth_store_2, (IMP)stencil_store_2, (IMP)end_encoding_2}};
    Class buffer = objc_getClass(AGX_CLASS "CommandBuffer");
    int complete[3];
    for (unsigned i = 0; i < 3; i++) {                    /* 少一个就不启用：只改描述符而不拦后面的 set，等于没改 */
        Class cls = objc_getClass(CLASSES[i]);
        complete[i] = cls != 0;
        for (unsigned k = 0; k < 4; k++)
            complete[i] = complete[i] && defines(cls, sel_registerName(NAMES[k]));
    }
    if (!buffer || !complete[0] || !defines(buffer, sel_registerName("renderCommandEncoderWithDescriptor:")))
        return;
    for (unsigned i = 0; i < 3; i++) {
        Class cls = objc_getClass(CLASSES[i]);
        if (!cls || (i == 2 && !complete[2]))
            continue;
        IMP *orig[] = {&store_orig[i].color, &store_orig[i].depth, &store_orig[i].stencil, &end_orig[i]};
        for (unsigned k = 0; k < 4; k++)
            hook_method(cls, NAMES[k], hooks[i][k], orig[k]);
    }
    hook_method(buffer, "renderCommandEncoderWithDescriptor:", (IMP)render_encoder, &render_encoder_orig);
    if (complete[2])
        hook_method(buffer, "parallelRenderCommandEncoderWithDescriptor:", (IMP)parallel_encoder, &parallel_encoder_orig);
}

static void sync_nop(id self, SEL _cmd) {}
static BOOL no(id self, SEL _cmd) { return NO; }
static BOOL yes(id self, SEL _cmd) { return YES; }
static uint64_t zero(id self, SEL _cmd) { return 0; }
static uint32_t one(id self, SEL _cmd) { return 1; }
static uint64_t compute_threads(id self, SEL _cmd) { return 512; }
static uint64_t compute_tg_memory(id self, SEL _cmd) { return 16384; }

/* 逐项实测不支持（管线创建失败/API 抛异常/结果错），或 A8X（Apple2 级）硬件本来没有 */
static const char *const UNSUPPORTED[] = {
    "supportsFragmentBufferWrites", "supportsRenderTextureWrites",
    "areRasterOrderGroupsSupported", "supportsRasterOrderGroups", "supportsRasterOrderGroupsColorAttachment",
    "supportsTileShaders", "supportsNonSquareTileShaders", "supportsImageBlocks", "supportsImageBlockSampleCoverageControl",
    "supportsQuadGroup", "isQuadDataSharingSupported", "supportsQuadShufflesAndBroadcast",
    "supportsNonUniformThreadgroupSize", "supportsBaseVertexInstanceDrawing", "supportsIndirectDrawAndDispatch",
    "supportsGFXIndirectCommandBuffers", "supportsCMPIndirectCommandBuffers",
    "supportsLayeredRendering", "supportsViewportAndScissorArray",
    "isBCTextureCompressionSupported", "supports3DBCTextures",
    "supportsPlacementHeaps", "isPlacementHeapSupported",  /* Metal 校验照样拒绝 MTLHeapTypePlacement（"not supported"），MoltenVK 却按家族去建 */
    "supportsMemorylessRenderTargets",                    /* 有帧缓冲读取后不需要；A8X 驱动按普通纹理取 memoryless 地址（0）会缺页卡死 */
    /* iPadOS 自己对 A8X 都答 NO；系统里只有 SceneKit 问，答 YES 它就不走自带的替代做法。实测：写立方体纹理、曲面细分建不出管线
     * （SceneKit 照样派发，驱动读空管线崩溃，“Hello”屏保就是），采样立方体纹理数组让编译器死循环 */
    "supportsReadWriteTextureCubeArguments", "supportsTextureCubeArray", "supportsTessellation",
    "supportsMSAADepthResolve", "supportsMSAAStencilResolve",
};
static const struct { const char *sel; IMP imp; } LIMITS[] = {
    {"maxTotalComputeThreadsPerThreadgroup", (IMP)compute_threads},   /* 管线实际上限 512 */
    {"maxComputeThreadgroupMemory", (IMP)compute_tg_memory},          /* 内部校验用 16384；公开上限另收紧到 16352（见文件头） */
};

/* 公开的 MTLDevice 上限与上面内部用的一致（_MTLDevice 按伪装的 A12 档给出更大的线程数与线程组内存；MPS、MoltenVK
 * 等按它们选核函数与分块大小，A8X 上建管线失败或越界）：在原值上收紧，不放大。类型编码对不上就不换。 */
#define A8X_MAX_THREADS 512
#define A8X_MAX_TG_MEMORY 16352               /* Apple A7/A8 表的 maxThreadgroupMemoryLength（见文件头） */
static IMP tg_memory_orig, threads_orig;

static uint64_t max_tg_memory(id self, SEL cmd)
{
    uint64_t v = ((uint64_t (*)(id, SEL))tg_memory_orig)(self, cmd);
    return v < A8X_MAX_TG_MEMORY ? v : A8X_MAX_TG_MEMORY;
}

static uint64_t clamp_threads(uint64_t v) { return v < A8X_MAX_THREADS ? v : A8X_MAX_THREADS; }

static mtl_size max_threads(id self, SEL cmd)
{
    mtl_size s = ((mtl_size (*)(id, SEL))threads_orig)(self, cmd);
    s.width = clamp_threads(s.width);
    s.height = clamp_threads(s.height);
    s.depth = clamp_threads(s.depth);
    return s;
}

static int is_size_encoding(const char *types)       /* "{?=QQQ}16@0:8" 或 "{MTLSize=QQQ}16@0:8" 等 */
{
    const char *eq = types && types[0] == '{' ? strchr(types, '=') : 0;
    return eq && !strncmp(eq, "=QQQ}", 5) && !strcmp(eq + 5, "16@0:8");
}

static void clamp_public_limits(Class cls)
{
    Method m = class_getInstanceMethod(cls, sel_registerName("maxThreadgroupMemoryLength"));
    if (m && !strcmp(method_getTypeEncoding(m), "Q16@0:8")) {
        tg_memory_orig = method_getImplementation(m);
        class_replaceMethod(cls, method_getName(m), (IMP)max_tg_memory, method_getTypeEncoding(m));
    }
    m = class_getInstanceMethod(cls, sel_registerName("maxThreadsPerThreadgroup"));
    if (m && is_size_encoding(method_getTypeEncoding(m))) {
        threads_orig = method_getImplementation(m);
        class_replaceMethod(cls, method_getName(m), (IMP)max_threads, method_getTypeEncoding(m));
    }
}

static const struct { const char *sel; IMP imp; const char *types; } METHODS[] = {
    {"isDepth24Stencil8PixelFormatSupported", (IMP)no, "B16@0:8"},
    {"supportsBCTextureCompression", (IMP)no, "B16@0:8"},
    {"isLowPower", (IMP)no, "B16@0:8"},
    {"isHeadless", (IMP)no, "B16@0:8"},
    {"isRemovable", (IMP)no, "B16@0:8"},
    {"location", (IMP)zero, "Q16@0:8"},            /* MTLDeviceLocationBuiltIn */
    {"locationNumber", (IMP)zero, "Q16@0:8"},
    {"maxTransferRate", (IMP)zero, "Q16@0:8"},
    {"peerGroupID", (IMP)zero, "Q16@0:8"},
    {"peerIndex", (IMP)zero, "I16@0:8"},
    {"peerCount", (IMP)one, "I16@0:8"},
};

/* agx_bc.c 在后面才 #include，这两个给 new_texture 用 */
static const bc_format *bc_format_of(id desc) { return bc_enabled && desc ? bc_find(bc_get(desc, "pixelFormat")) : 0; }
static id new_texture_bc(id self, SEL cmd, id desc)
{
    const bc_format *f;
    id copy = bc_descriptor(desc, &f);
    id texture = new_texture(self, cmd, copy);                 /* 描述符已不是 BC，只会递归一层 */
    ((void (*)(id, SEL))objc_msgSend)(copy, sel_registerName("release"));
    return bc_mark(texture, f);
}

/* A8X 只有一个 viewport / scissor（多个要 Apple5 起）。GL 渲染器在有几何着色器时一次设 16 个（GL_MAX_VIEWPORTS），驱动不检查
 * 个数，后 15 个写出界、盖掉编码器里当前管线的指针，下一次设深度状态就崩。只留第一个。 */
static IMP viewports_orig, scissors_orig;
static void set_viewports(id self, SEL cmd, const void *values, uint64_t count)
{
    point_state *s = bc_tracking && count ? point_of(self) : 0;
    if (s) {
        for (int i = 0; i < 4; i++)                           /* MTLViewport：originX、originY、width、height、… */
            s->viewport[i] = (float)((const double *)values)[i];
        s->negative = s->viewport[3] < 0;
    }
    ((void (*)(id, SEL, const void *, uint64_t))viewports_orig)(self, cmd, values, count > 1 ? 1 : count);
    if (s)
        share_viewport(s);
}
static void set_scissors(id self, SEL cmd, const void *values, uint64_t count)
{
    ((void (*)(id, SEL, const void *, uint64_t))scissors_orig)(self, cmd, values, count > 1 ? 1 : count);
}

/* GL 渲染器把几何着色器和变换反馈编成计算管线（GL IR → kernel，函数名都是 __main）。iPadOS 的编译器不会：几何着色器报
 * "Function __main was not found"，变换反馈让编译服务崩溃，重试完要等 30 多秒。结果都是退回 CPU 处理顶点，画面正确，
 * 所以直接报错，不去编。只在 GL 渲染器问过 refractDecodesBC 的进程里。 */
static IMP compute_pipeline_orig;
static id compute_pipeline(id self, SEL cmd, id desc, uint64_t options, id *reflection, id *error)
{
    id function = bc_tracking && desc ? ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("computeFunction")) : 0;
    id name = function ? ((id (*)(id, SEL))objc_msgSend)(function, sel_registerName("name")) : 0;
    const char *text = name ? ((const char *(*)(id, SEL))objc_msgSend)(name, sel_registerName("UTF8String")) : 0;
    if (!text || strcmp(text, "__main"))
        return ((id (*)(id, SEL, id, uint64_t, id *, id *))compute_pipeline_orig)(self, cmd, desc, options, reflection, error);
    if (error) {
        id domain = ((id (*)(id, SEL, const char *))objc_msgSend)((id)objc_getClass("NSString"), sel_registerName("stringWithUTF8String:"),
                                                                "refract-agx-shim");
        *error = ((id (*)(id, SEL, id, long, id))objc_msgSend)((id)objc_getClass("NSError"), sel_registerName("errorWithDomain:code:userInfo:"),
                                                             domain, 1, 0);
    }
    return 0;
}

__attribute__((constructor)) static void refract_agx_shim(void)
{
    Class blit = objc_getClass(AGX_CLASS "BlitContext");
    if (blit) {                                           /* 父类有报错实现，本类没有：addMethod 只加到本类 */
        class_addMethod(blit, sel_registerName("synchronizeResource:"), (IMP)sync_nop, "v24@0:8@16");
        class_addMethod(blit, sel_registerName("synchronizeTexture:slice:level:"), (IMP)sync_nop, "v40@0:8@16Q24Q32");
    }
    hook_draws();
    hook_store_actions();
    Class render = objc_getClass(AGX_CLASS "RenderContext");
    if (render) {
        hook_method(render, "setViewports:count:", (IMP)set_viewports, &viewports_orig);
        hook_method(render, "setScissorRects:count:", (IMP)set_scissors, &scissors_orig);
    }
    Class texture = objc_getClass(AGX_CLASS "Texture");
    if (texture)
        class_replaceMethod(texture, sel_registerName("canGenerateMipmapLevels"), (IMP)no, "B16@0:8");
    Class cls = objc_getClass(AGX_CLASS "Device");
    if (!cls)
        return;
    bc_install(blit, texture);
    if (bc_enabled)                                       /* gl_window_shim.m 据此才告诉 GL 渲染器 BC 的块大小 */
        class_addMethod(cls, sel_registerName("refractDecodesBC"), (IMP)bc_decodes, "B16@0:8");
    hook_method(cls, "newRenderPipelineStateWithDescriptor:options:reflection:error:", (IMP)pipeline_reflection, &pipeline_reflection_orig);
    for (unsigned i = 0; i < sizeof METHODS / sizeof *METHODS; i++) {
        SEL sel = sel_registerName(METHODS[i].sel);
        if (!class_respondsToSelector(cls, sel))
            class_addMethod(cls, sel, METHODS[i].imp, METHODS[i].types);
    }
    class_replaceMethod(cls, sel_registerName("isFramebufferReadSupported"), (IMP)yes, "B16@0:8");
    for (unsigned i = 0; i < sizeof UNSUPPORTED / sizeof *UNSUPPORTED; i++) {
        Method m = class_getInstanceMethod(cls, sel_registerName(UNSUPPORTED[i]));
        if (m)                                            /* 沿用原方法的类型编码；没有这个选择子的不凭空添加 */
            class_replaceMethod(cls, method_getName(m), (IMP)no, method_getTypeEncoding(m));
    }
    for (unsigned i = 0; i < sizeof LIMITS / sizeof *LIMITS; i++) {
        Method m = class_getInstanceMethod(cls, sel_registerName(LIMITS[i].sel));
        if (m)
            class_replaceMethod(cls, method_getName(m), LIMITS[i].imp, method_getTypeEncoding(m));
    }
    clamp_public_limits(cls);
    static const struct { const char *sel; IMP imp; IMP *orig; } HOOKS[] = {
        {"newTextureWithDescriptor:", (IMP)new_texture, &new_texture_orig},
        {"newComputePipelineStateWithDescriptor:options:reflection:error:", (IMP)compute_pipeline, &compute_pipeline_orig},
        {"allocBufferSubDataWithLength:options:alignment:heapIndex:bufferIndex:bufferOffset:", (IMP)sub_data, &sub_data_orig},
    };
    for (unsigned i = 0; i < sizeof HOOKS / sizeof *HOOKS; i++) {
        SEL sel = sel_registerName(HOOKS[i].sel);
        Method m = class_getInstanceMethod(cls, sel);
        if (m) {
            *HOOKS[i].orig = method_getImplementation(m);
            class_replaceMethod(cls, sel, HOOKS[i].imp, method_getTypeEncoding(m));
        }
    }
}
