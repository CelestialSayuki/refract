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
 * 做不到等价的仍交给原实现（照旧抛异常，不静默画错）。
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
#include <notify.h>
#include <objc/runtime.h>
#include <os/lock.h>
#include <os/log.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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
    if (((uint64_t (*)(id, SEL))objc_msgSend)(desc, sel_registerName("storageMode")) != STORAGE_MEMORYLESS)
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

#include "agx_base_draw.c"
#include "agx_bc.c"

static void draw_base(id self, SEL cmd, uint64_t type, uint64_t start, uint64_t count, uint64_t instances, uint64_t base)
{
    vb_state *shifted;
    uint32_t moved;
    if (base == 0)
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t))objc_msgSend)
            (self, sel_registerName("drawPrimitives:vertexStart:vertexCount:instanceCount:"), type, start, count, instances);
    else if (vb_shift(self, 0, base, &shifted, &moved)) {
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t))objc_msgSend)
            (self, sel_registerName("drawPrimitives:vertexStart:vertexCount:instanceCount:"), type, start, count, instances);
        vb_restore(self, shifted, moved);
    } else
        CALL_ORIG(0, void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t), self, cmd, type, start, count, instances, base);
}

static void draw_indexed_base(id self, SEL cmd, uint64_t type, uint64_t count, uint64_t index_type, id buffer, uint64_t offset,
                              uint64_t instances, int64_t base_vertex, uint64_t base_instance)
{
    vb_state *shifted;
    uint32_t moved;
    if (base_vertex == 0 && base_instance == 0)
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))objc_msgSend)
            (self, sel_registerName("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"),
             type, count, index_type, buffer, offset, instances);
    else if (vb_shift(self, base_vertex, base_instance, &shifted, &moved)) {
        ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))objc_msgSend)
            (self, sel_registerName("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"),
             type, count, index_type, buffer, offset, instances);
        vb_restore(self, shifted, moved);
    } else
        CALL_ORIG(1, void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t, int64_t, uint64_t),
                  self, cmd, type, count, index_type, buffer, offset, instances, base_vertex, base_instance);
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
    ((void (*)(id, SEL, mtl_size, mtl_size))objc_msgSend)(self, sel_registerName("dispatchThreadgroups:threadsPerThreadgroup:"), n, g);
}

static void hook_draws(void)
{
    static const char *const CLASSES[] = {"AGXA7RenderContext", "AGXA7SampledRenderContext"};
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
    Class device = objc_getClass("AGXA7Device");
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
 * set…StoreAction: 不再转给驱动。带 resolveTexture 的不动：Apple2 没有“保存并解析”，猜不出调用方最后要哪一种。
 * 位 0–7 是颜色附件，8 深度，9 模板；记在编码器上。 */
enum { STORE_STORE = 1, STORE_UNKNOWN = 4, DEPTH_BIT = 8, STENCIL_BIT = 9 };
static IMP render_encoder_orig;
static struct { IMP color, depth, stencil; } store_orig[MAX_DRAW_CLASSES];
static char forced_store_key;

static id attachment(id desc, unsigned bit)
{
    if (bit >= DEPTH_BIT)
        return ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName(bit == DEPTH_BIT ? "depthAttachment" : "stencilAttachment"));
    id colors = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("colorAttachments"));
    return ((id (*)(id, SEL, uint64_t))objc_msgSend)(colors, sel_registerName("objectAtIndexedSubscript:"), bit);
}

static id render_encoder(id self, SEL cmd, id desc)
{
    id copy = 0;
    uintptr_t forced = 0;
    for (unsigned bit = 0; desc && bit <= STENCIL_BIT; bit++) {
        id a = attachment(desc, bit);
        if (((uint64_t (*)(id, SEL))objc_msgSend)(a, sel_registerName("storeAction")) != STORE_UNKNOWN)
            continue;
        id texture = ((id (*)(id, SEL))objc_msgSend)(a, sel_registerName("texture"));
        if (!texture || ((uint64_t (*)(id, SEL))objc_msgSend)(texture, sel_registerName("sampleCount")) <= 1 ||
            ((id (*)(id, SEL))objc_msgSend)(a, sel_registerName("resolveTexture")))
            continue;
        if (!copy)                                        /* 不改调用方的描述符：它可能拿去画下一帧 */
            copy = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy"));
        ((void (*)(id, SEL, uint64_t))objc_msgSend)(attachment(copy, bit), sel_registerName("setStoreAction:"), STORE_STORE);
        forced |= 1u << bit;
    }
    id encoder = ((id (*)(id, SEL, id))render_encoder_orig)(self, cmd, copy ? copy : desc);
    if (copy)
        ((void (*)(id, SEL))objc_msgSend)(copy, sel_registerName("release"));
    if (encoder && forced) {
        id mask = ((id (*)(id, SEL, uint64_t))objc_msgSend)((id)objc_getClass("NSNumber"),
                                                            sel_registerName("numberWithUnsignedLongLong:"), forced);
        objc_setAssociatedObject(encoder, &forced_store_key, mask, OBJC_ASSOCIATION_RETAIN);
    }
    return encoder;
}

static int store_forced(id encoder, uint64_t bit)
{
    id mask = objc_getAssociatedObject(encoder, &forced_store_key);
    return mask && bit <= STENCIL_BIT &&
           (((uint64_t (*)(id, SEL))objc_msgSend)(mask, sel_registerName("unsignedLongLongValue")) >> bit & 1);
}

/* 每个编码器类各一份：子类里 [super …] 进父类那份时用的是父类自己的原实现 */
#define STORE_HOOKS(N) \
static void color_store_##N(id self, SEL cmd, uint64_t action, uint64_t index) \
{ \
    if (!store_forced(self, index)) \
        ((void (*)(id, SEL, uint64_t, uint64_t))store_orig[N].color)(self, cmd, action, index); \
} \
static void depth_store_##N(id self, SEL cmd, uint64_t action) \
{ \
    if (!store_forced(self, DEPTH_BIT)) \
        ((void (*)(id, SEL, uint64_t))store_orig[N].depth)(self, cmd, action); \
} \
static void stencil_store_##N(id self, SEL cmd, uint64_t action) \
{ \
    if (!store_forced(self, STENCIL_BIT)) \
        ((void (*)(id, SEL, uint64_t))store_orig[N].stencil)(self, cmd, action); \
}
STORE_HOOKS(0)
STORE_HOOKS(1)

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

static int is_shadow_composite_desc(id desc);
static char ws_shadow_pipe_key, ws_shadow_enc_key, ws_fixed_function_key, ws_fixed_pipe_key;
static void ws_shadow_pipeline(id device, id desc, id pipeline);
static IMP ws_rps2_orig, ws_setpipe_orig, ws_draw_orig, ws_drawi_orig, ws_drawidx_orig;

static id pipeline_reflection(id self, SEL cmd, id desc, uint64_t options, id *reflection, id *error)
{
    id pipeline = ((id (*)(id, SEL, id, uint64_t, id *, id *))pipeline_reflection_orig)(self, cmd, desc, options, reflection, error);
    if (pipeline && ws_setpipe_orig && is_shadow_composite_desc(desc))
        ws_shadow_pipeline(self, desc, pipeline);
    SEL gl = sel_registerName("openGLModeEnabled");
    if (pipeline && reflection && *reflection && class_respondsToSelector(object_getClass(desc), gl) &&
        ((BOOL (*)(id, SEL))objc_msgSend)(desc, gl)) {
        name_buffers(((id (*)(id, SEL))objc_msgSend)(*reflection, sel_registerName("vertexArguments")), VS_UBO_BASE, "vs");
        name_buffers(((id (*)(id, SEL))objc_msgSend)(*reflection, sel_registerName("fragmentArguments")), FS_UBO_BASE, "fs");
    }
    return pipeline;
}

/* WindowServer 的 ShadowCompositeFragment 用 address::clamp_to_zero 采样阴影图，而阴影图是 IOSurface（线性布局）：
 * A7（AGX G3）上这个组合会去读 0x8000xxxxx 的无效地址，BIF0 缺页，每 3.2 秒 GPU 挂起一次、画面冻结
 * （离屏已复现：普通纹理 + clamp_to_zero 正常，IOSurface + clamp_to_zero 必挂，IOSurface + clamp_to_edge 正常）。
 * 只在 WindowServer 里把它换成下面等价的着色器：clamp_to_edge 采样，边界外与边上半个像素的渐隐自己算。
 * 建不出来时不画阴影。关阴影（重启后恢复）：
 *   notifyutil -s com.refract.agx.shadow 1 && notifyutil -p com.refract.agx.shadow */
#define SHADOW_NOTE "com.refract.agx.shadow"
static const char SHADOW_SOURCE[] =
"#include <metal_stdlib>\n"
"using namespace metal;\n"
"struct V { float4 pos [[position]]; float2 tex; };\n"
"struct Args { float brightness, fade, hdr_scale; };\n"
"struct Noise { float scale, inv_width, clamp, pad; float2 offset; };\n"
"constant bool enable_rgba_shadow [[function_constant(0)]];\n"
"constant bool enable_noise [[function_constant(1)]];\n"
"constant bool enable_hdr [[function_constant(2)]];\n"
"constant bool enable_fade [[function_constant(3)]];\n"
"fragment float4 RefractShadow(V v [[stage_in]], texture2d<float> image [[texture(0)]],\n"
"        texture2d<float> noise_tex [[texture(9), function_constant(enable_noise)]],\n"
"        constant Args &args [[buffer(0)]],\n"
"        constant Noise &noise [[buffer(7), function_constant(enable_noise)]]) {\n"
"    constexpr sampler edge(address::clamp_to_edge, filter::linear);\n"
"    constexpr sampler tile(address::repeat, filter::nearest);\n"
"    float2 size = float2(image.get_width(), image.get_height());\n"
"    float2 inside = saturate(min(v.tex, size - v.tex) + 0.5f);\n"
"    float4 c = image.sample(edge, v.tex / size) * (inside.x * inside.y);\n"
"    if (!enable_rgba_shadow) c = float4(0, 0, 0, c.r);\n"
"    if (enable_fade) c *= args.fade;\n"
"    if (enable_hdr) c.rgb *= args.hdr_scale;\n"
"    if (enable_noise) {\n"
"        float n = noise_tex.sample(tile, v.pos.xy * noise.inv_width + noise.offset).a - 0.5f;\n"
"        if (fract(c.a) != 0) c.a = saturate(c.a + n * noise.scale);\n"
"    }\n"
"    return c;\n"
"}\n";

static int is_shadow_composite_desc(id desc)
{
    if (!desc)
        return 0;
    id ff = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("fragmentFunction"));
    id fn = ff ? ((id (*)(id, SEL))objc_msgSend)(ff, sel_registerName("name")) : 0;
    const char *s = fn ? ((const char *(*)(id, SEL))objc_msgSend)(fn, sel_registerName("UTF8String")) : 0;
    return s && strstr(s, "ShadowComposite") != 0;
}

static IMP ws_function_orig, ws_function_async_orig;

/* 用同一组函数常量建一份 RefractShadow，挂在原函数上 */
static void ws_shadow_function(id library, id function, id name, id values)
{
    const char *text = name ? ((const char *(*)(id, SEL))objc_msgSend)(name, sel_registerName("UTF8String")) : 0;
    if (!function || !values || !text || strcmp(text, "ShadowCompositeFragment") ||
        objc_getAssociatedObject(function, &ws_fixed_function_key))
        return;
    static os_unfair_lock lock = OS_UNFAIR_LOCK_INIT;
    static id fixed_library;
    id string = (id)objc_getClass("NSString"), error = 0;
    id (*string_with)(id, SEL, const char *) = (id (*)(id, SEL, const char *))objc_msgSend;
    os_unfair_lock_lock(&lock);
    if (!fixed_library) {
        id device = ((id (*)(id, SEL))objc_msgSend)(library, sel_registerName("device"));
        fixed_library = ((id (*)(id, SEL, id, id, id *))objc_msgSend)(device, sel_registerName("newLibraryWithSource:options:error:"),
            string_with(string, sel_registerName("stringWithUTF8String:"), SHADOW_SOURCE), 0, &error);
    }
    id source = fixed_library;
    os_unfair_lock_unlock(&lock);
    id fixed = source ? ((id (*)(id, SEL, id, id, id *))ws_function_orig)(source, sel_registerName("newFunctionWithName:constantValues:error:"),
        string_with(string, sel_registerName("stringWithUTF8String:"), "RefractShadow"), values, &error) : 0;
    if (!fixed) {
        os_log_error(OS_LOG_DEFAULT, "refract-agx shadow: %{public}s failed", source ? "function" : "library");
        return;
    }
    objc_setAssociatedObject(function, &ws_fixed_function_key, fixed, OBJC_ASSOCIATION_RETAIN);
    ((void (*)(id, SEL))objc_msgSend)(fixed, sel_registerName("release"));
}

static id ws_function(id self, SEL cmd, id name, id values, id *error)
{
    id function = ((id (*)(id, SEL, id, id, id *))ws_function_orig)(self, cmd, name, values, error);
    ws_shadow_function(self, function, name, values);
    return function;
}

static void ws_function_async(id self, SEL cmd, id name, id values, void (^done)(id, id))
{
    ((void (*)(id, SEL, id, id, void (^)(id, id)))ws_function_async_orig)(self, cmd, name, values, ^(id function, id error) {
        ws_shadow_function(self, function, name, values);
        done(function, error);
    });
}

/* 给阴影管线做标记，并建好换用 RefractShadow 的那一份 */
static void ws_shadow_pipeline(id device, id desc, id pipeline)
{
    if (objc_getAssociatedObject(pipeline, &ws_shadow_pipe_key))
        return;
    objc_setAssociatedObject(pipeline, &ws_shadow_pipe_key, pipeline, OBJC_ASSOCIATION_ASSIGN);
    id function = objc_getAssociatedObject(((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("fragmentFunction")), &ws_fixed_function_key);
    id fixed = 0;
    if (function) {
        id copy = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy"));
        ((void (*)(id, SEL, id))objc_msgSend)(copy, sel_registerName("setFragmentFunction:"), function);
        fixed = ((id (*)(id, SEL, id, id *))ws_rps2_orig)(device, sel_registerName("newRenderPipelineStateWithDescriptor:error:"), copy, 0);
        ((void (*)(id, SEL))objc_msgSend)(copy, sel_registerName("release"));
    }
    os_log(OS_LOG_DEFAULT, "refract-agx shadow: replacement pipeline %d", fixed != 0);
    if (!fixed)
        return;
    objc_setAssociatedObject(pipeline, &ws_fixed_pipe_key, fixed, OBJC_ASSOCIATION_RETAIN);
    ((void (*)(id, SEL))objc_msgSend)(fixed, sel_registerName("release"));
}

static int ws_shadow_off(void)
{
    static os_unfair_lock lock = OS_UNFAIR_LOCK_INIT;
    static int token = -1;
    static uint64_t state;
    int changed = 0;
    os_unfair_lock_lock(&lock);
    if (token < 0 && notify_register_check(SHADOW_NOTE, &token) != NOTIFY_STATUS_OK)
        token = -1;
    if (token >= 0 && notify_check(token, &changed) == NOTIFY_STATUS_OK && changed)
        notify_get_state(token, &state);
    int off = state != 0;
    os_unfair_lock_unlock(&lock);
    return off;
}

/* 每次绘制前调；返回 0 = 跳过这次绘制 */
static int ws_shadow_draw(id self)
{
    id pipeline = objc_getAssociatedObject(self, &ws_shadow_enc_key);
    if (!pipeline)
        return 1;
    id fixed = objc_getAssociatedObject(pipeline, &ws_fixed_pipe_key);
    if (!fixed || ws_shadow_off())
        return 0;
    ((void (*)(id, SEL, id))ws_setpipe_orig)(self, sel_registerName("setRenderPipelineState:"), fixed);
    return 1;
}

static id ws_rps2(id self, SEL cmd, id desc, id *error)
{
    id pipeline = ((id (*)(id, SEL, id, id *))ws_rps2_orig)(self, cmd, desc, error);
    if (pipeline && is_shadow_composite_desc(desc))
        ws_shadow_pipeline(self, desc, pipeline);
    return pipeline;
}

static void ws_setpipe(id self, SEL cmd, id pipeline)
{
    ((void (*)(id, SEL, id))ws_setpipe_orig)(self, cmd, pipeline);
    id tag = pipeline ? objc_getAssociatedObject(pipeline, &ws_shadow_pipe_key) : 0;
    objc_setAssociatedObject(self, &ws_shadow_enc_key, tag, OBJC_ASSOCIATION_ASSIGN);
}

static void ws_draw(id self, SEL cmd, uint64_t type, uint64_t start, uint64_t count)
{
    if (!ws_shadow_draw(self))
        return;
    ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t))ws_draw_orig)(self, cmd, type, start, count);
}

static void ws_drawi(id self, SEL cmd, uint64_t type, uint64_t start, uint64_t count, uint64_t instances)
{
    if (!ws_shadow_draw(self))
        return;
    ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t))ws_drawi_orig)(self, cmd, type, start, count, instances);
}

static void ws_drawidx(id self, SEL cmd, uint64_t type, uint64_t count, uint64_t itype, id buf, uint64_t off, uint64_t instances)
{
    if (!ws_shadow_draw(self))
        return;
    ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))ws_drawidx_orig)(self, cmd, type, count, itype, buf, off, instances);
}

static void hook_method(Class cls, const char *name, IMP imp, IMP *orig);

static void hook_ws_shadow(Class dev)
{
    const char *prog = getprogname();
    if (!prog || strcmp(prog, "WindowServer") != 0)
        return;
    Class rc = objc_getClass("AGXA7RenderContext"), library = objc_getClass("_MTLLibrary");
    if (!rc)
        return;
    if (library)
        hook_method(library, "newFunctionWithName:constantValues:error:", (IMP)ws_function, &ws_function_orig);
    if (ws_function_orig)
        hook_method(library, "newFunctionWithName:constantValues:completionHandler:", (IMP)ws_function_async, &ws_function_async_orig);
    Method m = class_getInstanceMethod(dev, sel_registerName("newRenderPipelineStateWithDescriptor:error:"));
    if (m) {
        ws_rps2_orig = method_getImplementation(m);
        class_replaceMethod(dev, method_getName(m), (IMP)ws_rps2, method_getTypeEncoding(m));
    }
    m = class_getInstanceMethod(rc, sel_registerName("setRenderPipelineState:"));
    if (m) {
        ws_setpipe_orig = method_getImplementation(m);
        class_replaceMethod(rc, method_getName(m), (IMP)ws_setpipe, method_getTypeEncoding(m));
    }
    m = class_getInstanceMethod(rc, sel_registerName("drawPrimitives:vertexStart:vertexCount:"));
    if (m) {
        ws_draw_orig = method_getImplementation(m);
        class_replaceMethod(rc, method_getName(m), (IMP)ws_draw, method_getTypeEncoding(m));
    }
    m = class_getInstanceMethod(rc, sel_registerName("drawPrimitives:vertexStart:vertexCount:instanceCount:"));
    if (m) {
        ws_drawi_orig = method_getImplementation(m);
        class_replaceMethod(rc, method_getName(m), (IMP)ws_drawi, method_getTypeEncoding(m));
    }
    m = class_getInstanceMethod(rc, sel_registerName("drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"));
    if (m) {
        ws_drawidx_orig = method_getImplementation(m);
        class_replaceMethod(rc, method_getName(m), (IMP)ws_drawidx, method_getTypeEncoding(m));
    }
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

static void hook_store_actions(void)
{
    static const char *const CLASSES[] = {"AGXA7RenderContext", "AGXA7SampledRenderContext"};
    const IMP hooks[][3] = {{(IMP)color_store_0, (IMP)depth_store_0, (IMP)stencil_store_0},
                            {(IMP)color_store_1, (IMP)depth_store_1, (IMP)stencil_store_1}};
    Class buffer = objc_getClass("AGXA7CommandBuffer"), base = objc_getClass(CLASSES[0]);
    SEL create = sel_registerName("renderCommandEncoderWithDescriptor:");
    /* 少一个就整体不启用：只改描述符而不拦后面的 set，等于没改 */
    if (!buffer || !base || !defines(buffer, create) || !defines(base, sel_registerName("setColorStoreAction:atIndex:")) ||
        !defines(base, sel_registerName("setDepthStoreAction:")) || !defines(base, sel_registerName("setStencilStoreAction:")))
        return;
    for (unsigned i = 0; i < 2; i++) {
        Class cls = objc_getClass(CLASSES[i]);
        if (!cls)
            continue;
        hook_method(cls, "setColorStoreAction:atIndex:", hooks[i][0], &store_orig[i].color);
        hook_method(cls, "setDepthStoreAction:", hooks[i][1], &store_orig[i].depth);
        hook_method(cls, "setStencilStoreAction:", hooks[i][2], &store_orig[i].stencil);
    }
    hook_method(buffer, "renderCommandEncoderWithDescriptor:", (IMP)render_encoder, &render_encoder_orig);
}

static void sync_nop(id self, SEL _cmd) {}
static BOOL no(id self, SEL _cmd) { return NO; }
static BOOL yes(id self, SEL _cmd) { return YES; }
static uint64_t zero(id self, SEL _cmd) { return 0; }
static uint32_t one(id self, SEL _cmd) { return 1; }
static uint64_t four(id self, SEL _cmd) { return 4; }
static uint64_t compute_threads(id self, SEL _cmd) { return 512; }
static uint64_t compute_tg_memory(id self, SEL _cmd) { return 16384; }

/* 逐项实测不支持（管线创建失败/API 抛异常/结果错），或 A7（Apple1 级）硬件本来没有 */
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
    "supportsMemorylessRenderTargets",                    /* A7 驱动按普通纹理取 memoryless 地址会缺页卡死 */
    "supportsASTCTextureCompression",                     /* A7（Apple1）不支持 ASTC（Apple2/A8 起才有） */
    "supports32BitFloatFiltering", "supports32BitMSAA",
    "supportsReadWriteTextureCubeArguments", "supportsTextureCubeArray", "supportsTessellation",      /* 同 A8X，只有 SceneKit 问 */
    "supportsMSAADepthResolve", "supportsMSAAStencilResolve",
};
static const struct { const char *sel; IMP imp; } LIMITS[] = {
    {"maxTotalComputeThreadsPerThreadgroup", (IMP)compute_threads},   /* 管线实际上限 512 */
    {"maxComputeThreadgroupMemory", (IMP)compute_tg_memory},          /* 内部校验用 16384；公开上限另收紧到 16352（见文件头） */
    {"maxColorAttachments", (IMP)four},                               /* A7 Framebuffer 只有 4 个颜色附件 */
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

static uint64_t feature_profile_a7(id self, SEL _cmd) { return 6; }

__attribute__((constructor)) static void refract_agx_shim(void)
{
    Class blit = objc_getClass("AGXA7BlitContext");
    if (blit) {                                           /* 父类有报错实现，本类没有：addMethod 只加到本类 */
        class_addMethod(blit, sel_registerName("synchronizeResource:"), (IMP)sync_nop, "v24@0:8@16");
        class_addMethod(blit, sel_registerName("synchronizeTexture:slice:level:"), (IMP)sync_nop, "v40@0:8@16Q24Q32");
    }
    hook_draws();
    hook_store_actions();
    Class texture = objc_getClass("AGXA7Texture");
    if (texture)
        class_replaceMethod(texture, sel_registerName("canGenerateMipmapLevels"), (IMP)no, "B16@0:8");
    Class cls = objc_getClass("AGXA7Device");
    if (!cls)
        return;
    class_replaceMethod(cls, sel_registerName("featureProfile"), (IMP)feature_profile_a7, "Q16@0:8");
    bc_install(blit, texture);
    if (bc_enabled)                                       /* gl_window_shim.m 据此才告诉 GL 渲染器 BC 的块大小 */
        class_addMethod(cls, sel_registerName("refractDecodesBC"), (IMP)bc_decodes, "B16@0:8");
    hook_method(cls, "newRenderPipelineStateWithDescriptor:options:reflection:error:", (IMP)pipeline_reflection, &pipeline_reflection_orig);
    hook_ws_shadow(cls);
    for (unsigned i = 0; i < sizeof METHODS / sizeof *METHODS; i++) {
        SEL sel = sel_registerName(METHODS[i].sel);
        if (!class_respondsToSelector(cls, sel))
            class_addMethod(cls, sel, METHODS[i].imp, METHODS[i].types);
    }
    class_replaceMethod(cls, sel_registerName("isFramebufferReadSupported"), (IMP)yes, "B16@0:8");   /* A7 实测 [[color(0)]] 读取正确；回 NO 时圆角被切成斜角 */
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
