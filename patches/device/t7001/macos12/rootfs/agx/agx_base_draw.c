/* 一、baseVertex / baseInstance；二、大于 1 的 stepRate（见 vb_step_in）。
 *
 * A8X 没有 baseVertex/baseInstance，驱动一律抛 APINotSupported；这里用“平移顶点缓冲偏移”的办法画出同样的结果。
 * 由 agx_shim.c 直接 #include。
 *
 * Metal 的语义：按顶点步进的属性取第 baseVertex + 顶点号 个元素，按实例步进的取第 baseInstance + 实例号/stepRate 个。
 * 所以画之前把每个用到的缓冲偏移加上 base × stride，画完还原，属性读到的内容就和原调用一样。
 * 做不到等价的一律返回 0，由调用方交给原实现（照旧抛异常，不静默画错）：
 *   - 着色器自己读 [[instance_id]] / [[vertex_id]]（它们应当包含 base），而且不是从源码编译的。看顶点函数位码里有没有
 *     air.instance_id / air.vertex_id；拿不到位码按“读了”处理。从源码编译的在编译前就改好了（见 agx_base_source.c），
 *     画之前把 base 写进它多出来的那个槽，平时是 0；
 *   - 用到的槽没绑缓冲、或是 setVertexBytes 的内联数据；平移后偏移为负。
 *
 * 需要知道两样东西：管线的顶点布局（建管线时从描述符记下，挂在管线对象上）和编码器每个槽当前的偏移（记在编码器上）。
 * 只在 /System、/usr 以外的程序里启用：系统自己的程序不走这条路，WindowServer 等不多担一层风险。
 */
#include <Block.h>
#include <mach-o/dyld.h>
#include <stdatomic.h>

#define VB_SLOTS 31
typedef struct { uint64_t location, length; } vb_range;
typedef struct { uint32_t instance_mask, vertex_mask, reads_instance_id, reads_vertex_id, stepped_mask, base_slot; uint64_t stride[VB_SLOTS], rate[VB_SLOTS]; } vb_layout;
typedef struct { const vb_layout *layout; uint32_t bound, stepping, base_slot; uint64_t base_instance, offset[VB_SLOTS]; id buffer[VB_SLOTS]; } vb_state;

static char vb_layout_key, vb_state_key;
static int vb_steps;                              /* 换掉大于 1 的 stepRate（画实例的方法都接管了才行） */
static _Atomic uint32_t vb_generation = 1;        /* 任一编码器结束就加一：各线程缓存的指针随之作废（地址可能被新编码器复用） */
static __thread struct { id self; vb_state *state; uint32_t generation; } vb_cache;

#define VB_SEND(type, ...) ((type (*)(id, SEL, ##__VA_ARGS__))objc_msgSend)

static id vb_data(const void *bytes, uint64_t length)          /* +0 的 NSMutableData，由关联对象持有 */
{
    return VB_SEND(id, const void *, uint64_t)((id)objc_getClass("NSMutableData"), sel_registerName("dataWithBytes:length:"), bytes, length);
}

static void *vb_bytes(id data) { return data ? VB_SEND(void *)(data, SELECTOR("mutableBytes")) : 0; }

static vb_state *vb_state_of(id encoder)
{
    uint32_t generation = atomic_load_explicit(&vb_generation, memory_order_acquire);
    if (vb_cache.self == encoder && vb_cache.generation == generation)
        return vb_cache.state;
    id data = objc_getAssociatedObject(encoder, &vb_state_key);
    if (!data) {
        static const vb_state empty;
        data = vb_data(&empty, sizeof empty);
        objc_setAssociatedObject(encoder, &vb_state_key, data, OBJC_ASSOCIATION_RETAIN);
    }
    vb_cache.self = encoder;
    vb_cache.state = vb_bytes(data);
    vb_cache.generation = generation;
    return vb_cache.state;
}

#include "agx_base_source.c"

/* ---- 建管线：从描述符记下顶点布局 ---- */
static int vb_describe(id descriptor, vb_layout *out)
{
    memset(out, 0, sizeof *out);
    id function = VB_SEND(id)(descriptor, sel_registerName("vertexFunction"));
    id vertex = VB_SEND(id)(descriptor, sel_registerName("vertexDescriptor"));
    if (!function)
        return 0;
    /* 没有顶点描述符（着色器自己按编号取数据）：下面取到的都是 0，两个掩码为空 */
    id attributes = VB_SEND(id)(vertex, sel_registerName("attributes")), layouts = VB_SEND(id)(vertex, sel_registerName("layouts"));
    SEL at = sel_registerName("objectAtIndexedSubscript:");
    for (uint64_t i = 0; i < VB_SLOTS; i++) {
        id attribute = VB_SEND(id, uint64_t)(attributes, at, i);
        if (!VB_SEND(uint64_t)(attribute, sel_registerName("format")))
            continue;
        uint64_t slot = VB_SEND(uint64_t)(attribute, sel_registerName("bufferIndex"));
        if (slot >= VB_SLOTS)
            return 0;
        id layout = VB_SEND(id, uint64_t)(layouts, at, slot);
        uint64_t step = VB_SEND(uint64_t)(layout, sel_registerName("stepFunction"));
        out->stride[slot] = VB_SEND(uint64_t)(layout, sel_registerName("stride"));
        if (step == 1)                                          /* MTLVertexStepFunctionPerVertex */
            out->vertex_mask |= 1u << slot;
        else if (step == 2) {                                   /* PerInstance */
            out->instance_mask |= 1u << slot;
            out->rate[slot] = VB_SEND(uint64_t)(layout, sel_registerName("stepRate"));
            if (vb_steps && out->rate[slot] > 1)
                out->stepped_mask |= 1u << slot;
        } else if (step != 0)                                     /* 曲面细分的步进方式 */
            return 0;
    }
    SEL bitcode = sel_registerName("bitcodeData");
    id code = class_respondsToSelector(object_getClass(function), bitcode) ? VB_SEND(id)(function, bitcode) : 0;
    if (code && !VB_SEND(BOOL, Class)(code, sel_registerName("isKindOfClass:"), objc_getClass("NSData")))
        code = 0;
    const void *bytes = code ? VB_SEND(const void *)(code, sel_registerName("bytes")) : 0;
    uint64_t length = code ? VB_SEND(uint64_t)(code, sel_registerName("length")) : 0;
    out->reads_instance_id = !bytes || memmem(bytes, length, "air.instance_id", 15) || memmem(bytes, length, "air.base_instance", 17);
    out->reads_vertex_id = !bytes || memmem(bytes, length, "air.vertex_id", 13) || memmem(bytes, length, "air.base_vertex", 15);
    const char *name = bytes ? memmem(bytes, length, VB_BASE_NAME, sizeof VB_BASE_NAME - 1) : 0;
    if (name && (size_t)((const char *)bytes + length - name) >= sizeof VB_BASE_NAME + 1) {
        const char *digits = name + sizeof VB_BASE_NAME - 1;
        unsigned slot = (unsigned)(digits[0] - '0') * 10 + (unsigned)(digits[1] - '0');
        if (slot >= VB_BASE_LOW && slot <= VB_BASE_HIGH) {
            out->base_slot = slot;
            out->reads_instance_id = out->reads_vertex_id = 0;
        }
    }
    return 1;
}

static void vb_attach(id pipeline, const vb_layout *layout)
{
    if (pipeline)
        objc_setAssociatedObject(pipeline, &vb_layout_key, vb_data(layout, sizeof *layout), OBJC_ASSOCIATION_RETAIN);
}

/* 有大于 1 的 stepRate：返回改成 1 的描述符副本（+1），否则返回 0 */
static id vb_unstep(id descriptor, const vb_layout *layout)
{
    if (!layout->stepped_mask)
        return 0;
    id copy = VB_SEND(id)(descriptor, sel_registerName("copy"));
    id vertex = VB_SEND(id)(VB_SEND(id)(descriptor, sel_registerName("vertexDescriptor")), sel_registerName("copy"));
    id layouts = VB_SEND(id)(vertex, sel_registerName("layouts"));
    for (uint32_t m = layout->stepped_mask; m; m &= m - 1)
        VB_SEND(void, uint64_t)(VB_SEND(id, uint64_t)(layouts, sel_registerName("objectAtIndexedSubscript:"), __builtin_ctz(m)),
                                sel_registerName("setStepRate:"), 1);
    VB_SEND(void, id)(copy, sel_registerName("setVertexDescriptor:"), vertex);
    VB_SEND(void)(vertex, sel_registerName("release"));
    return copy;
}

static void vb_drop(id object) { if (object) VB_SEND(void)(object, sel_registerName("release")); }

static IMP vb_new_error, vb_new_reflection, vb_new_async, vb_new_async_options;

static id vb_new_pipeline(id self, SEL cmd, id descriptor, id *error)
{
    vb_layout layout;
    int known = vb_describe(descriptor, &layout);
    id plain = known ? vb_unstep(descriptor, &layout) : 0;
    id pipeline = ((id (*)(id, SEL, id, id *))vb_new_error)(self, cmd, plain ? plain : descriptor, error);
    vb_drop(plain);
    if (known)
        vb_attach(pipeline, &layout);
    return pipeline;
}

static id vb_new_pipeline_reflection(id self, SEL cmd, id descriptor, uint64_t options, id *reflection, id *error)
{
    vb_layout layout;
    int known = vb_describe(descriptor, &layout);
    id plain = known ? vb_unstep(descriptor, &layout) : 0;
    id pipeline = ((id (*)(id, SEL, id, uint64_t, id *, id *))vb_new_reflection)
        (self, cmd, plain ? plain : descriptor, options, reflection, error);
    vb_drop(plain);
    if (known)
        vb_attach(pipeline, &layout);
    return pipeline;
}

static void vb_new_pipeline_async(id self, SEL cmd, id descriptor, void (^done)(id, id))
{
    vb_layout layout;
    if (!done || !vb_describe(descriptor, &layout)) {
        ((void (*)(id, SEL, id, void (^)(id, id)))vb_new_async)(self, cmd, descriptor, done);
        return;
    }
    void (^wrapped)(id, id) = Block_copy(^(id pipeline, id error) { vb_attach(pipeline, &layout); done(pipeline, error); });
    id plain = vb_unstep(descriptor, &layout);
    ((void (*)(id, SEL, id, void (^)(id, id)))vb_new_async)(self, cmd, plain ? plain : descriptor, wrapped);
    vb_drop(plain);
    Block_release(wrapped);
}

static void vb_new_pipeline_async_options(id self, SEL cmd, id descriptor, uint64_t options, void (^done)(id, id, id))
{
    vb_layout layout;
    if (!done || !vb_describe(descriptor, &layout)) {
        ((void (*)(id, SEL, id, uint64_t, void (^)(id, id, id)))vb_new_async_options)(self, cmd, descriptor, options, done);
        return;
    }
    void (^wrapped)(id, id, id) = Block_copy(^(id pipeline, id reflection, id error) { vb_attach(pipeline, &layout); done(pipeline, reflection, error); });
    id plain = vb_unstep(descriptor, &layout);
    ((void (*)(id, SEL, id, uint64_t, void (^)(id, id, id)))vb_new_async_options)(self, cmd, plain ? plain : descriptor, options, wrapped);
    vb_drop(plain);
    Block_release(wrapped);
}

/* ---- 编码器：记下当前管线布局与每个槽的偏移。两个类各一份原实现（子类里调 super 会再进父类那份，重复记录无害） ---- */
static struct { IMP pipeline, buffer, buffers, offset, bytes, end, draw, indexed; } vb_orig[MAX_DRAW_CLASSES];

static void vb_note(id self, uint64_t slot, id buffer, uint64_t offset)
{
    if (slot >= VB_SLOTS)
        return;
    vb_state *s = vb_state_of(self);
    s->offset[slot] = offset;
    s->buffer[slot] = buffer;
    s->bound = buffer ? s->bound | 1u << slot : s->bound & ~(1u << slot);
}

/* 大于 1 的 stepRate：A8X 上 iPadOS 的驱动取错地址，整个命令缓冲报 Invalid Resource 作废（纯 Metal 也一样，缓冲多大都不行；
 * 0 和 1 正常）。建管线时把 stepRate 改成 1，画之前在 CPU 上把每个元素重复 stepRate 份放进临时缓冲，画完换回原来的。
 * 缓冲内容读不到（GPU 专用、setVertexBytes）时这次不画，总比整个命令缓冲作废好。 */
/* 改过源码的顶点函数从 s->base_slot 读 base。这个槽归我们用时，程序往里绑的东西只记下来不转发，换到别的管线时再绑回去。 */
static __thread int vb_own_bytes;

static void vb_base_write(id self, uint32_t slot, int64_t base_vertex, uint64_t base_instance)
{
    uint32_t base[2] = {(uint32_t)base_vertex, (uint32_t)base_instance};
    vb_own_bytes++;
    VB_SEND(void, const void *, uint64_t, uint64_t)(self, SELECTOR("setVertexBytes:length:atIndex:"), base, sizeof base, slot);
    vb_own_bytes--;
}

static void vb_base_bind(id self, vb_state *s)
{
    uint32_t old = s->base_slot, slot = s->layout ? s->layout->base_slot : 0;
    if (slot == old)
        return;
    s->base_slot = 0;
    if (old && s->bound >> old & 1)
        VB_SEND(void, id, uint64_t, uint64_t)(self, SELECTOR("setVertexBuffer:offset:atIndex:"), s->buffer[old], s->offset[old], old);
    if (slot)
        vb_base_write(self, slot, 0, 0);
    s->base_slot = slot;
}

static int vb_base_taken(id self, uint64_t slot) { return slot && vb_state_of(self)->base_slot == slot; }

typedef struct { uint32_t mask; id buffer[VB_SLOTS]; uint64_t offset[VB_SLOTS]; } vb_step;
enum { VB_STEP_MAX = 256 << 20 };

static void vb_step_out(id self, vb_step *step)
{
    vb_state *s = vb_state_of(self);
    for (uint32_t m = step->mask; m; m &= m - 1) {
        unsigned i = __builtin_ctz(m);
        VB_SEND(void, id, uint64_t, uint64_t)(self, SELECTOR("setVertexBuffer:offset:atIndex:"), step->buffer[i], step->offset[i], i);
    }
    if (step->mask)
        s->stepping = 0;
}

/* 返回 0：不能画 */
static int vb_step_in(id self, uint64_t instances, vb_step *step)
{
    step->mask = 0;
    if (!vb_steps)
        return 1;
    vb_state *s = vb_state_of(self);
    const vb_layout *l = s->layout;
    if (!l || !l->stepped_mask || s->stepping || !instances)
        return 1;
    for (uint32_t m = l->stepped_mask; m; m &= m - 1) {
        unsigned i = __builtin_ctz(m);
        uint64_t stride = l->stride[i], rate = l->rate[i], count = (instances - 1) / rate + 1;
        if (!stride)
            continue;
        id source = s->bound >> i & 1 ? s->buffer[i] : 0;
        uint8_t *in = source && instances <= VB_STEP_MAX / stride && s->base_instance <= UINT32_MAX
            ? bc_read_pending(source, s->offset[i] + s->base_instance * stride, count * stride) : 0;
        uint8_t *out = in ? malloc(instances * stride) : 0;
        for (uint64_t k = 0; out && k < instances; k++)
            memcpy(out + k * stride, in + k / rate * stride, stride);
        id copy = out ? bc_upload_buffer(source, out, instances * stride) : 0;
        free(in);
        free(out);
        if (!copy) {
            vb_step_out(self, step);
            return 0;
        }
        step->buffer[i] = source;
        step->offset[i] = s->offset[i];
        step->mask |= 1u << i;
        s->stepping = 1;
        VB_SEND(void, id, uint64_t, uint64_t)(self, SELECTOR("setVertexBuffer:offset:atIndex:"), copy, 0, i);
        /* 命令缓冲不一定 retain 资源：执行完再放 */
        VB_SEND(void, void (^)(id))(VB_SEND(id)(self, SELECTOR("commandBuffer")), SELECTOR("addCompletedHandler:"), ^(id done) {
            (void)done;
            bc_release(copy);
        });
    }
    return 1;
}

#define VB_ENCODER(N) \
static void vb_draw_##N(id self, SEL cmd, uint64_t type, uint64_t start, uint64_t count, uint64_t instances) { \
    vb_step step; \
    if (!vb_step_in(self, instances, &step)) \
        return; \
    ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, uint64_t))vb_orig[N].draw)(self, cmd, type, start, count, instances); \
    vb_step_out(self, &step); } \
static void vb_indexed_##N(id self, SEL cmd, uint64_t type, uint64_t count, uint64_t index_type, id buffer, uint64_t offset, uint64_t instances) { \
    vb_step step; \
    if (!vb_step_in(self, instances, &step)) \
        return; \
    ((void (*)(id, SEL, uint64_t, uint64_t, uint64_t, id, uint64_t, uint64_t))vb_orig[N].indexed) \
        (self, cmd, type, count, index_type, buffer, offset, instances); \
    vb_step_out(self, &step); } \
static void vb_set_pipeline_##N(id self, SEL cmd, id pipeline) { \
    vb_state_of(self)->layout = pipeline ? vb_bytes(objc_getAssociatedObject(pipeline, &vb_layout_key)) : 0; \
    ((void (*)(id, SEL, id))vb_orig[N].pipeline)(self, cmd, pipeline); \
    vb_base_bind(self, vb_state_of(self)); } \
static void vb_set_buffer_##N(id self, SEL cmd, id buffer, uint64_t offset, uint64_t slot) { \
    vb_note(self, slot, buffer, offset); \
    if (vb_base_taken(self, slot)) \
        return; \
    ((void (*)(id, SEL, id, uint64_t, uint64_t))vb_orig[N].buffer)(self, cmd, buffer, offset, slot); } \
static void vb_set_buffers_##N(id self, SEL cmd, const id *buffers, const uint64_t *offsets, vb_range range) { \
    for (uint64_t i = 0; i < range.length && range.location + i < VB_SLOTS; i++) \
        vb_note(self, range.location + i, buffers[i], offsets[i]); \
    ((void (*)(id, SEL, const id *, const uint64_t *, vb_range))vb_orig[N].buffers)(self, cmd, buffers, offsets, range); \
    uint32_t base = vb_state_of(self)->base_slot; \
    if (base && base - range.location < range.length) \
        vb_base_write(self, base, 0, 0); } \
static void vb_set_offset_##N(id self, SEL cmd, uint64_t offset, uint64_t slot) { \
    if (slot < VB_SLOTS) \
        vb_state_of(self)->offset[slot] = offset; \
    if (vb_base_taken(self, slot)) \
        return; \
    ((void (*)(id, SEL, uint64_t, uint64_t))vb_orig[N].offset)(self, cmd, offset, slot); } \
static void vb_set_bytes_##N(id self, SEL cmd, const void *bytes, uint64_t length, uint64_t slot) { \
    if (!vb_own_bytes) { \
        vb_note(self, slot, 0, 0); \
        if (vb_base_taken(self, slot)) \
            return; \
    } \
    ((void (*)(id, SEL, const void *, uint64_t, uint64_t))vb_orig[N].bytes)(self, cmd, bytes, length, slot); } \
static void vb_end_##N(id self, SEL cmd) { \
    atomic_fetch_add_explicit(&vb_generation, 1, memory_order_release); \
    ((void (*)(id, SEL))vb_orig[N].end)(self, cmd); }
VB_ENCODER(0)
VB_ENCODER(1)

static int vb_enabled;

/* 把各槽平移 base × stride；成功返回 1，*moved 是动过的槽。不能等价时一个都不动，返回 0。 */
static int vb_shift(id self, int64_t base_vertex, uint64_t base_instance, vb_state **state, uint32_t *moved)
{
    if (!vb_enabled)
        return 0;
    vb_state *s = vb_state_of(self);
    const vb_layout *l = s->layout;
    if (!l || (base_instance && l->reads_instance_id) || (base_vertex && l->reads_vertex_id))
        return 0;
    uint32_t mask = (base_vertex ? l->vertex_mask : 0) | (base_instance ? l->instance_mask & ~l->stepped_mask : 0);
    int64_t to[VB_SLOTS];
    for (uint32_t m = mask; m; m &= m - 1) {
        unsigned i = __builtin_ctz(m);
        int64_t delta;
        if (!(s->bound >> i & 1) ||
            __builtin_mul_overflow(l->vertex_mask >> i & 1 ? base_vertex : (int64_t)base_instance, (int64_t)l->stride[i], &delta) ||
            __builtin_add_overflow((int64_t)s->offset[i], delta, &to[i]) || to[i] < 0)
            return 0;
    }
    SEL set = SELECTOR("setVertexBufferOffset:atIndex:");
    uint64_t old[VB_SLOTS];
    memcpy(old, s->offset, sizeof old);
    for (uint32_t m = mask; m; m &= m - 1) {
        unsigned i = __builtin_ctz(m);
        VB_SEND(void, uint64_t, uint64_t)(self, set, (uint64_t)to[i], i);
    }
    memcpy(s->offset, old, sizeof old);                         /* 记录里保留调用方的偏移，还原时照它写 */
    if (s->base_slot)
        vb_base_write(self, s->base_slot, base_vertex, base_instance);
    s->base_instance = base_instance;                           /* stepRate 大于 1 的槽由 vb_step_in 处理 */
    *state = s;
    *moved = mask;
    return 1;
}

static void vb_restore(id self, vb_state *s, uint32_t moved)
{
    SEL set = SELECTOR("setVertexBufferOffset:atIndex:");
    s->base_instance = 0;
    if (s->base_slot)
        vb_base_write(self, s->base_slot, 0, 0);
    for (uint32_t m = moved; m; m &= m - 1) {
        unsigned i = __builtin_ctz(m);
        VB_SEND(void, uint64_t, uint64_t)(self, set, s->offset[i], i);
    }
}

/* ---- 从源码编译：先试改过的，编译不过再用原来的（错误信息也就是原来的） ---- */
static IMP vb_source_error, vb_source_async;

static id vb_rewritten(id source)                              /* +0 */
{
    const char *text = source ? VB_SEND(const char *)(source, sel_registerName("UTF8String")) : 0;
    char *fresh = text ? vb_rewrite(text) : 0;
    id string = fresh ? VB_SEND(id, const char *)((id)objc_getClass("NSString"), sel_registerName("stringWithUTF8String:"), fresh) : 0;
    free(fresh);
    return string;
}

static id vb_library(id self, SEL cmd, id source, id options, id *error)
{
    id (*compile)(id, SEL, id, id, id *) = (id (*)(id, SEL, id, id, id *))vb_source_error;
    id fresh = vb_rewritten(source), library = fresh ? compile(self, cmd, fresh, options, 0) : 0;
    return library ? library : compile(self, cmd, source, options, error);
}

static void vb_library_async(id self, SEL cmd, id source, id options, void (^done)(id, id))
{
    void (*compile)(id, SEL, id, id, void (^)(id, id)) = (void (*)(id, SEL, id, id, void (^)(id, id)))vb_source_async;
    id fresh = done ? vb_rewritten(source) : 0;
    if (!fresh) {
        compile(self, cmd, source, options, done);
        return;
    }
    id kept = VB_SEND(id)(source, sel_registerName("copy")), kept_options = VB_SEND(id)(options, sel_registerName("copy"));
    void (^wrapped)(id, id) = Block_copy(^(id library, id error) {
        if (library)
            done(library, error);
        else
            compile(self, cmd, kept, kept_options, done);
        vb_drop(kept);
        vb_drop(kept_options);
    });
    compile(self, cmd, fresh, options, wrapped);
    Block_release(wrapped);
}

/* 设备类自己没有定义时加一份，父类（别的设备也用）不动 */
static void vb_hook_source(Class device, const char *name, IMP imp, IMP *orig)
{
    SEL sel = sel_registerName(name);
    Method m = class_getInstanceMethod(device, sel);
    if (!m)
        return;
    *orig = method_getImplementation(m);
    if (!class_addMethod(device, sel, imp, method_getTypeEncoding(m)))
        method_setImplementation(m, imp);
}

static void vb_hook(Class cls, const char *name, IMP imp, IMP *orig)
{
    Method m = class_getInstanceMethod(cls, sel_registerName(name));
    *orig = method_getImplementation(m);
    method_setImplementation(m, imp);
}

/* classes[0] 必须自己定义全部方法；少一个就整体不启用。 */
static void vb_install(const Class *classes, unsigned count, Class device)
{
    static const char *const NAMES[] = {"setRenderPipelineState:", "setVertexBuffer:offset:atIndex:", "setVertexBuffers:offsets:withRange:",
                                        "setVertexBufferOffset:atIndex:", "setVertexBytes:length:atIndex:", "endEncoding"};
    static const char *const CREATE[] = {"newRenderPipelineStateWithDescriptor:error:", "newRenderPipelineStateWithDescriptor:options:reflection:error:",
                                         "newRenderPipelineStateWithDescriptor:completionHandler:",
                                         "newRenderPipelineStateWithDescriptor:options:completionHandler:"};
    IMP hooks[2][6] = {{(IMP)vb_set_pipeline_0, (IMP)vb_set_buffer_0, (IMP)vb_set_buffers_0, (IMP)vb_set_offset_0, (IMP)vb_set_bytes_0, (IMP)vb_end_0},
                       {(IMP)vb_set_pipeline_1, (IMP)vb_set_buffer_1, (IMP)vb_set_buffers_1, (IMP)vb_set_offset_1, (IMP)vb_set_bytes_1, (IMP)vb_end_1}};
    char path[1024] = "";
    uint32_t size = sizeof path;
    if (!count || !device || _NSGetExecutablePath(path, &size) || !strncmp(path, "/System/", 8) || !strncmp(path, "/usr/", 5))
        return;
    for (unsigned i = 0; i < 6; i++)
        if (!defines(classes[0], sel_registerName(NAMES[i])))
            return;
    for (unsigned i = 0; i < 4; i++)
        if (!defines(device, sel_registerName(CREATE[i])))
            return;
    for (unsigned c = 0; c < count && c < 2; c++) {
        IMP *orig = &vb_orig[c].pipeline;
        for (unsigned i = 0; i < 6; i++)
            if (defines(classes[c], sel_registerName(NAMES[i])))
                vb_hook(classes[c], NAMES[i], hooks[c][i], &orig[i]);
    }
    static const char *const DRAWS[] = {"drawPrimitives:vertexStart:vertexCount:instanceCount:",
                                        "drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:"};
    const IMP draws[2][2] = {{(IMP)vb_draw_0, (IMP)vb_indexed_0}, {(IMP)vb_draw_1, (IMP)vb_indexed_1}};
    vb_steps = defines(classes[0], sel_registerName(DRAWS[0])) && defines(classes[0], sel_registerName(DRAWS[1])) &&
        class_respondsToSelector(classes[0], sel_registerName("commandBuffer"));
    for (unsigned c = 0; vb_steps && c < count && c < 2; c++)
        for (unsigned i = 0; i < 2; i++)
            if (defines(classes[c], sel_registerName(DRAWS[i])))
                vb_hook(classes[c], DRAWS[i], draws[c][i], i ? &vb_orig[c].indexed : &vb_orig[c].draw);
    vb_hook(device, CREATE[0], (IMP)vb_new_pipeline, &vb_new_error);
    vb_hook(device, CREATE[1], (IMP)vb_new_pipeline_reflection, &vb_new_reflection);
    vb_hook(device, CREATE[2], (IMP)vb_new_pipeline_async, &vb_new_async);
    vb_hook(device, CREATE[3], (IMP)vb_new_pipeline_async_options, &vb_new_async_options);
    vb_hook_source(device, "newLibraryWithSource:options:error:", (IMP)vb_library, &vb_source_error);
    vb_hook_source(device, "newLibraryWithSource:options:completionHandler:", (IMP)vb_library_async, &vb_source_async);
    vb_enabled = 1;
}
