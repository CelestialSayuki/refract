/* OpenGL 窗口（NSOpenGLContext 挂到 NSView：SDL、GLFW、Qt、NSOpenGLView…）在 A8X 的 GPU 上显示。
 *
 * 作为 AppleMetalOpenGLRenderer 的依赖加载（ipados.py 在其加载命令末尾追加），只在走 GPU 的 GL 程序里。
 *
 * macOS 上 CGLSetSurface → gldAttachDrawable 用 -[MTLIOAccelGLDrawable initWithDevice:] 建窗口 drawable：
 * IOAccelGLDrawableCreate → IOServiceOpen(加速器, 类型 9)。iPadOS 的内核驱动（AGXAcceleratorG4G）没有这个
 * user client（0xe00002c7），CGLSetSurface 返回 kCGLBadAddress，窗口全黑（CAOpenGLLayer 不经过这里，不受影响）。
 * 内核在这里做的只是给出两块 IOSurface（序号 0、1，窗口表面大小），渲染器在两块之间交替画。于是：
 *
 * 0. 加载时先试开一次类型 9：只有内核确实没有这个 user client（kIOReturnUnsupported）才启用下面的模拟，
 *    其他机器、其他失败原因一律走原实现。要替换的方法先核对 type encoding，对不上就整体不装。
 * 1. 模拟的 MTLIOAccelGLDrawable：IOSurface 在这里建，大小取同一表面号的 NSCGLSurface（AppKit 的离屏视图表面，
 *    -size 是像素大小）；lookupIOSurfaceAtIndex: 返回 +1（渲染器会 release）。
 * 2. 渲染器随后调 gfxIODataBindSurface（libGFXShared，经 GLEngine 给的回调表）让窗口服务器把表面绑到 GPU，
 *    窗口服务器同样要内核 drawable，失败；对模拟 drawable 没有意义，忽略其失败。回调表在渲染器数据段里按
 *    符号名认（函数不导出，dlsym 找不到；dladdr 能从 shared cache 的本地符号表认出，已上机确认），
 *    写之前核对页可写；没找到下次建 drawable 时再找。该函数 5 个参数都在寄存器里，原样转发，不依赖具体类型。
 * 3. 显示：AppKit 的 -[NSCGLSurface flushRect:] 先向窗口服务器要表面的 GPU 绑定（SLSGetSurfaceBinding），
 *    没有就不出图。改为在 -[NSOpenGLContext flushBuffer] 之后把这一帧的 IOSurface 设成视图 layer 上一个
 *    子 layer 的 contents（AppKit 最终也是交给 Core Animation）。
 *    - 哪块是这一帧：渲染器第 1 帧画在 0 号，之后每次 flushBuffer 交替；缓冲重建（大小变化、clearDrawable）
 *      时计数归零；单缓冲的像素格式始终是 0 号。
 *    - 这一帧的绘制排上 GPU 之后才交给 Core Animation（不撕裂），但不阻塞渲染线程（glFinish 会让 PPSSPP 从 60 帧掉到 37 帧）：
 *      flushBuffer 期间提交的 Metal 命令缓冲挂上 scheduled 回调（同 presentDrawable），这一帧的命令缓冲都已排上 GPU
 *      且 flush 已返回时，在最后一个回调的线程上换上这一帧（帧号只增不减）。不能等主线程，也不能换上旧帧：见 Frame 前的说明。
 *    - 换图（改子 layer 的 contents）在显式 CATransaction 里做，任何线程都可以；挂子 layer 要改 AppKit 的视图树，
 *      交给主线程，主线程一直不处理主队列时等 8 帧后才在渲染线程上挂。视图没有 layer 时（老 SDK 编译的程序）
 *      打开 wantsLayer。
 *    - context 解绑（clearDrawable、换视图、释放）时移除子 layer，并删掉 context → 表面号的记录。
 */
#import <Foundation/Foundation.h>
#import <IOSurface/IOSurface.h>
#import <QuartzCore/QuartzCore.h>
#import <OpenGL/OpenGL.h>
#import <OpenGL/gl.h>
#import <IOKit/IOKitLib.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>
#import <objc/message.h>
#include <dlfcn.h>
#include <stdatomic.h>
#include <os/lock.h>
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <mach/mach.h>

typedef struct {                             /* MTLIOAccelGLDrawable 的 _surfaceConfig */
    uint64_t window_mode;
    int32_t width, height, sfc_width, sfc_height;
    uint32_t config_bits, status_bits;
    uint64_t texture_ram;
} SurfaceConfig;

static const void *kBuffers = &kBuffers;     /* 模拟 drawable 的 IOSurface 数组；只有模拟的才有 */
static const void *kFrames = &kFrames;       /* 自上次建缓冲以来提交的帧数 */
static const void *kLayer = &kLayer;         /* 视图上用来显示的子 layer */
static const void *kShown = &kShown;         /* 视图上已换上的最新帧号 */
static ptrdiff_t g_config;
static NSMapTable *g_surfaces;               /* 表面号 → NSCGLSurface（弱） */
static NSMapTable *g_contexts;               /* CGLContextObj → 表面号（context 解绑/释放时删） */
static NSMapTable *g_drawables;              /* 表面号 → 模拟 drawable（弱） */

static NSMutableArray *buffers(id drawable) { return objc_getAssociatedObject(drawable, kBuffers); }
static void reset_frames(id drawable) { objc_setAssociatedObject(drawable, kFrames, nil, OBJC_ASSOCIATION_RETAIN); }

/* --- 0. 内核是否没有 GL drawable user client --- */
static BOOL kernel_lacks_gl_drawable(void)
{
    io_service_t accel = IOServiceGetMatchingService(kIOMasterPortDefault, IOServiceMatching("IOAccelerator"));
    if (!accel) return NO;
    io_connect_t conn = 0;
    kern_return_t kr = IOServiceOpen(accel, mach_task_self(), 9, &conn);
    if (kr == KERN_SUCCESS) IOServiceClose(conn);
    IOObjectRelease(accel);
    return kr == kIOReturnUnsupported;
}

/* --- 2. gfxIODataBindSurface --- */
typedef int (*bind_fn)(uintptr_t, uintptr_t, uintptr_t, uintptr_t, uintptr_t);
static bind_fn g_bind;
static int bind_surface(uintptr_t a, uintptr_t b, uintptr_t c, uintptr_t d, uintptr_t e)
{
    g_bind(a, b, c, d, e);
    return 0;                                /* 窗口服务器没有内核 drawable 可绑：模拟 drawable 不需要 */
}

static BOOL writable(void *address)
{
    vm_address_t region = (vm_address_t)address;
    vm_size_t size = 0;
    vm_region_basic_info_data_64_t info;
    mach_msg_type_number_t count = VM_REGION_BASIC_INFO_COUNT_64;
    mach_port_t object = MACH_PORT_NULL;
    if (vm_region_64(mach_task_self(), &region, &size, VM_REGION_BASIC_INFO_64, (vm_region_info_t)&info, &count, &object))
        return NO;
    return region <= (vm_address_t)address && (info.protection & VM_PROT_WRITE);
}

static void patch_bind_callback(void)
{
    static atomic_bool done;
    static os_unfair_lock lock = OS_UNFAIR_LOCK_INIT;
    if (atomic_load(&done)) return;
    os_unfair_lock_lock(&lock);
    for (uint32_t i = 0; !atomic_load(&done) && i < _dyld_image_count(); i++) {
        if (!strstr(_dyld_get_image_name(i), "/AppleMetalOpenGLRenderer")) continue;
        const struct mach_header_64 *mh = (const void *)_dyld_get_image_header(i);
        unsigned long size;
        uint8_t *data = getsegmentdata(mh, "__DATA", &size);
        /* 回调表指针存在渲染器 __DATA 里（GLEngine 初始化时写入），表中某项就是 gfxIODataBindSurface */
        for (unsigned long off = 0; data && off + 8 <= size && !atomic_load(&done); off += 8) {
            void **table = *(void ***)(data + off);
            void *copy[16];
            vm_size_t got = 0;
            if (!table || ((uintptr_t)table & 7) ||       /* 安全读：不是可读地址就跳过 */
                vm_read_overwrite(mach_task_self(), (vm_address_t)table, sizeof copy, (vm_address_t)copy, &got) || got != sizeof copy)
                continue;
            for (int k = 0; k < 16; k++) {
                Dl_info info;
                if (copy[k] && dladdr(copy[k], &info) && info.dli_saddr == copy[k] && info.dli_sname &&
                    !strcmp(info.dli_sname, "gfxIODataBindSurface") && writable(&table[k])) {
                    g_bind = (bind_fn)copy[k];
                    table[k] = (void *)bind_surface;
                    atomic_store(&done, true);
                    break;
                }
            }
        }
    }
    os_unfair_lock_unlock(&lock);
}

/* --- 1. 模拟 drawable --- */
static IMP o_init, o_set, o_lookup, o_clear, o_interval, o_rect, o_dealloc;

static id drawable_init(id self, SEL cmd, id device)
{
    Class cls = object_getClass(self);
    id r = ((id (*)(id, SEL, id))o_init)(self, cmd, device);
    if (r) return r;
    r = class_createInstance(cls, 0);        /* 原对象已在失败的 init 里释放 */
    objc_setAssociatedObject(r, kBuffers, [NSMutableArray array], OBJC_ASSOCIATION_RETAIN);
    patch_bind_callback();
    return r;
}

static int drawable_set(id self, SEL cmd, unsigned sid, unsigned long mode, unsigned depth, unsigned face, unsigned level,
                        unsigned vol, unsigned fixed, unsigned scale, unsigned sw, unsigned sh)
{
    NSMutableArray *bufs = buffers(self);
    if (!bufs)
        return ((int (*)(id, SEL, unsigned, unsigned long, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned))
                o_set)(self, cmd, sid, mode, depth, face, level, vol, fixed, scale, sw, sh);
    id surface;
    @synchronized(g_surfaces) { surface = [[g_surfaces objectForKey:@(sid)] retain]; }
    CGSize size = surface ? ((CGSize (*)(id, SEL))objc_msgSend)(surface, sel_registerName("size")) : CGSizeMake(sw, sh);
    [surface release];
    int w = (int)size.width, h = (int)size.height;
    if (w <= 0 || h <= 0) return 0;
    SurfaceConfig *cfg = (SurfaceConfig *)((char *)self + g_config);
    if (cfg->width != w || cfg->height != h || !bufs.count) {
        [bufs removeAllObjects];
        NSDictionary *p = @{(id)kIOSurfaceWidth: @(w), (id)kIOSurfaceHeight: @(h), (id)kIOSurfaceBytesPerElement: @4,
                            (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA')};
        for (int i = 0; i < 2; i++) {
            IOSurfaceRef s = IOSurfaceCreate((CFDictionaryRef)p);
            if (s) { [bufs addObject:(id)s]; CFRelease(s); }
        }
        reset_frames(self);                  /* 渲染器从新的 0 号开始画 */
    }
    @synchronized(g_surfaces) { [g_drawables setObject:self forKey:@(sid)]; }
    cfg->window_mode = mode;
    cfg->width = cfg->sfc_width = w;
    cfg->height = cfg->sfc_height = h;
    cfg->texture_ram = (uint64_t)w * h * 4 * 2;
    return 0;
}

static id drawable_lookup(id self, SEL cmd, unsigned long i)
{
    NSMutableArray *bufs = buffers(self);
    if (!bufs) return ((id (*)(id, SEL, unsigned long))o_lookup)(self, cmd, i);
    return i < bufs.count ? [bufs[i] retain] : nil;          /* +1：和内核给的一样，渲染器会 release */
}

static int drawable_clear(id self, SEL cmd)
{
    NSMutableArray *bufs = buffers(self);
    if (!bufs) return ((int (*)(id, SEL))o_clear)(self, cmd);
    [bufs removeAllObjects];
    reset_frames(self);
    memset((char *)self + g_config, 0, sizeof(SurfaceConfig));
    return 0;
}

static int drawable_interval(id self, SEL cmd, int a, int b)
{ return buffers(self) ? 0 : ((int (*)(id, SEL, int, int))o_interval)(self, cmd, a, b); }

static int drawable_rect(id self, SEL cmd, unsigned x, unsigned y, unsigned w, unsigned h)
{ return buffers(self) ? 0 : ((int (*)(id, SEL, unsigned, unsigned, unsigned, unsigned))o_rect)(self, cmd, x, y, w, h); }

static void drawable_dealloc(id self, SEL cmd)
{
    if (!buffers(self)) { ((void (*)(id, SEL))o_dealloc)(self, cmd); return; }
    objc_removeAssociatedObjects(self);
    struct objc_super super = {self, [NSObject class]};
    ((void (*)(struct objc_super *, SEL))objc_msgSendSuper)(&super, cmd);   /* 没有内核引用，不调 IOAccelGLDrawableRelease */
}

/* --- 3. AppKit：表面号、上下文与显示 --- */
static IMP o_attach, o_flush, o_ctx_clear, o_ctx_setview, o_ctx_dealloc;

static void on_main(dispatch_block_t block)
{
    if ([NSThread isMainThread]) block();
    else dispatch_async(dispatch_get_main_queue(), block);
}

static const void *kWaited = &kWaited;       /* 等主线程挂子 layer 已等了几帧 */

static CALayer *attach(id view)              /* 在视图的 layer 上挂子 layer；调用方持有 @synchronized(view) */
{
    CALayer *layer = objc_getAssociatedObject(view, kLayer);
    if (layer) return layer;
    CALayer *host = ((CALayer *(*)(id, SEL))objc_msgSend)(view, sel_registerName("layer"));
    if (!host) {                             /* 老 SDK 编译的程序：视图默认没有 layer */
        ((void (*)(id, SEL, BOOL))objc_msgSend)(view, sel_registerName("setWantsLayer:"), YES);
        host = ((CALayer *(*)(id, SEL))objc_msgSend)(view, sel_registerName("layer"));
        if (!host) return nil;
    }
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    layer = [CALayer layer];
    layer.contentsGravity = kCAGravityResize;
    layer.frame = host.bounds;
    [host addSublayer:layer];
    [CATransaction commit];
    objc_setAssociatedObject(view, kLayer, layer, OBJC_ASSOCIATION_RETAIN);
    return layer;
}

/* 换图：任何线程都可以（显式 CATransaction 下改 CALayer 属性是线程安全的）。帧号只增不减。挂子 layer 要动 AppKit 的视图树，
 * 交给主线程；主线程一直不处理主队列（渲染循环和事件循环都在别的线程上转）时，等 8 帧后才在本线程挂。 */
static void show(id view, id frame, unsigned long number)
{
    CALayer *layer;
    BOOL main = [NSThread isMainThread];
    @synchronized(view) {
        NSNumber *shown = objc_getAssociatedObject(view, kShown);
        if (shown && number <= shown.unsignedLongValue) return;   /* 不回退到旧帧：渲染器要等旧帧的 IOSurface 不再显示才往里画 */
        objc_setAssociatedObject(view, kShown, @(number), OBJC_ASSOCIATION_RETAIN);
        layer = objc_getAssociatedObject(view, kLayer);
        if (!layer) {
            unsigned long waited = [objc_getAssociatedObject(view, kWaited) unsignedLongValue];
            if (main || waited >= 8)
                layer = attach(view);
            else {
                objc_setAssociatedObject(view, kWaited, @(waited + 1), OBJC_ASSOCIATION_RETAIN);
                if (!waited) {
                    [view retain];
                    dispatch_async(dispatch_get_main_queue(), ^{ @synchronized(view) { attach(view); } [view release]; });
                }
            }
        }
        [layer retain];
    }
    if (!layer) return;
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    layer.frame = layer.superlayer.bounds;
    layer.contents = frame;
    /* Core Animation 认同一块 IOSurface 时会用缓存的旧内容（GPU 写入不改 IOSurface 的 seed）：告诉它内容变了。
     * 不用 IOSurfaceLock 改 seed：它会等 GPU，而这里可能正是 Metal 的回调线程，会互相等死。 */
    if ([layer respondsToSelector:@selector(setContentsChanged)])
        ((void (*)(id, SEL))objc_msgSend)(layer, @selector(setContentsChanged));
    [CATransaction commit];
    [layer release];
}

static void hide(id view)                    /* 主线程 */
{
    CALayer *layer;
    @synchronized(view) {
        objc_setAssociatedObject(view, kShown, nil, OBJC_ASSOCIATION_RETAIN);
        objc_setAssociatedObject(view, kWaited, nil, OBJC_ASSOCIATION_RETAIN);
        layer = [objc_getAssociatedObject(view, kLayer) retain];
        objc_setAssociatedObject(view, kLayer, nil, OBJC_ASSOCIATION_RETAIN);
    }
    [layer removeFromSuperlayer];
    [layer release];
}

/* 一帧：flushBuffer 期间（本线程）提交的命令缓冲都挂"已排上 GPU"（scheduled）回调，计数归零时（flush 已返回且这些
 * 命令缓冲都已排上）在归零的线程上换上这一帧。和 Metal 的 presentDrawable 一样按 scheduled 换：GPU 按排上的顺序执行，
 * 窗口服务器之后的合成排在这一帧的绘制之后，不会读到没画完的；按 completed 换会让渲染器多等（PPSSPP 60 → 42 帧）。必须换上最新这一帧：渲染器只有两块 IOSurface，要等上一块不再显示才往里画；换上旧帧
 * （或等主线程——SDL 等的主线程正卡在 flush 里等这块）会互相等死。 */
typedef struct { atomic_int pending; id view, surface; unsigned long number; } Frame;

static void frame_release(Frame *f)          /* 计数归零的一方换图并释放 */
{
    if (atomic_fetch_sub(&f->pending, 1) != 1) return;
    show(f->view, f->surface, f->number);
    [f->view release]; [f->surface release];
    free(f);
}

static __thread Frame *flushing;
static IMP o_commit;
static atomic_ulong g_numbers;               /* 全进程递增的帧号 */

static void buffer_commit(id self, SEL cmd)
{
    Frame *f = flushing;
    if (f) {
        atomic_fetch_add(&f->pending, 1);
        ((void (*)(id, SEL, void (^)(id)))objc_msgSend)(self, sel_registerName("addScheduledHandler:"), ^(id buffer) {
            frame_release(f);
        });
    }
    ((void (*)(id, SEL))o_commit)(self, cmd);
}

static BOOL single_buffered(id context)
{
    id format = ((id (*)(id, SEL))objc_msgSend)(context, sel_registerName("pixelFormat"));
    GLint value = 1;
    if (format)
        ((void (*)(id, SEL, GLint *, uint32_t, GLint))objc_msgSend)(format, sel_registerName("getValues:forAttribute:forVirtualScreen:"),
                                                                   &value, 5 /* NSOpenGLPFADoubleBuffer */, 0);
    return value == 0;
}

static BOOL surface_attach(id self, SEL cmd, void *ctx)
{
    unsigned sid = ((unsigned (*)(id, SEL))objc_msgSend)(self, sel_registerName("surfaceID"));
    @synchronized(g_surfaces) {
        [g_surfaces setObject:self forKey:@(sid)];
        [g_contexts setObject:@(sid) forKey:[NSValue valueWithPointer:ctx]];
    }
    return ((BOOL (*)(id, SEL, void *))o_attach)(self, cmd, ctx);
}

static void forget_context(id context)       /* context 解绑：删记录，移除视图上的子 layer */
{
    void *ctx = ((void *(*)(id, SEL))objc_msgSend)(context, sel_registerName("CGLContextObj"));
    @synchronized(g_surfaces) { [g_contexts removeObjectForKey:[NSValue valueWithPointer:ctx]]; }
    id view = [((id (*)(id, SEL))objc_msgSend)(context, sel_registerName("view")) retain];
    if (view) on_main(^{ hide(view); [view release]; });
}

static void context_flush(id self, SEL cmd)
{
    void *ctx = ((void *(*)(id, SEL))objc_msgSend)(self, sel_registerName("CGLContextObj"));
    id drawable = nil;
    @synchronized(g_surfaces) {
        NSNumber *sid = [g_contexts objectForKey:[NSValue valueWithPointer:ctx]];
        if (sid) drawable = [[g_drawables objectForKey:sid] retain];
    }
    NSMutableArray *bufs = drawable ? buffers(drawable) : nil;
    if (!bufs.count) {
        ((void (*)(id, SEL))o_flush)(self, cmd);
        [drawable release];
        return;
    }
    unsigned long frame = [objc_getAssociatedObject(drawable, kFrames) unsignedLongValue];   /* 这一帧画在哪块 */
    id surface = [bufs[single_buffered(self) ? 0 : frame % bufs.count] retain];
    id view = [((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("view")) retain];
    Frame *f = calloc(1, sizeof *f);
    atomic_init(&f->pending, 1);             /* 这一份由 flush 返回后释放 */
    f->view = [view retain]; f->surface = [surface retain];
    f->number = atomic_fetch_add(&g_numbers, 1) + 1;
    flushing = view ? f : NULL;
    ((void (*)(id, SEL))o_flush)(self, cmd);
    flushing = NULL;
    objc_setAssociatedObject(drawable, kFrames, @(frame + 1), OBJC_ASSOCIATION_RETAIN);
    if (view) frame_release(f);              /* 没有提交命令缓冲时就在这里换 */
    else { [f->surface release]; free(f); }  /* 没有视图：不可能有回调挂上（flushing 只在有视图时用到） */
    [view release]; [surface release];
    [drawable release];
}

static void context_clear(id self, SEL cmd) { forget_context(self); ((void (*)(id, SEL))o_ctx_clear)(self, cmd); }

static void context_setview(id self, SEL cmd, id view)
{
    id old = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("view"));
    if (old != view) forget_context(self);
    ((void (*)(id, SEL, id))o_ctx_setview)(self, cmd, view);
}

static void context_dealloc(id self, SEL cmd) { forget_context(self); ((void (*)(id, SEL))o_ctx_dealloc)(self, cmd); }

/* renderTargetArrayLength = 1（单层）与 0 等价；A8X 没有分层渲染，校验拒绝任何 > 0（渲染器给窗口 drawable 设 1） */
static IMP o_layers;
static void set_layers(id self, SEL cmd, NSUInteger n) { ((void (*)(id, SEL, NSUInteger))o_layers)(self, cmd, n <= 1 ? 0 : n); }

/* 要替换的方法和它们在 21G115 上的 type encoding；有一个对不上就整体不装 */
static const struct { const char *cls, *sel, *types; IMP fn; IMP *orig; } HOOKS[] = {
    {"MTLIOAccelGLDrawable", "initWithDevice:", "@24@0:8@16", (IMP)drawable_init, &o_init},
    {"MTLIOAccelGLDrawable", "setDrawableSurface:mode:colorDepthMode:face:level:volatile:fixedSource:scaleOptions:scaledWidth:scaledHeight:",
     "i60@0:8I16Q20I28I32I36I40I44I48I52I56", (IMP)drawable_set, &o_set},
    {"MTLIOAccelGLDrawable", "lookupIOSurfaceAtIndex:", "@24@0:8Q16", (IMP)drawable_lookup, &o_lookup},
    {"MTLIOAccelGLDrawable", "clearDrawable", "i16@0:8", (IMP)drawable_clear, &o_clear},
    {"MTLIOAccelGLDrawable", "setSwapInterval:limit:", "i24@0:8i16i20", (IMP)drawable_interval, &o_interval},
    {"MTLIOAccelGLDrawable", "setSwapRectX:y:w:h:", "i32@0:8I16I20I24I28", (IMP)drawable_rect, &o_rect},
    {"MTLIOAccelGLDrawable", "dealloc", "v16@0:8", (IMP)drawable_dealloc, &o_dealloc},
    {"NSCGLSurface", "attachCGLContext:", NULL, (IMP)surface_attach, &o_attach},          /* 参数是 CGLContextObj，encoding 很长 */
    {"NSOpenGLContext", "flushBuffer", "v16@0:8", (IMP)context_flush, &o_flush},
    {"NSOpenGLContext", "clearDrawable", "v16@0:8", (IMP)context_clear, &o_ctx_clear},
    {"NSOpenGLContext", "setView:", "v24@0:8@16", (IMP)context_setview, &o_ctx_setview},
    {"NSOpenGLContext", "dealloc", "v16@0:8", (IMP)context_dealloc, &o_ctx_dealloc},
};

__attribute__((constructor)) static void init(void)
{
    Class layers = objc_getClass("MTLRenderPassDescriptorInternal");
    Method m = layers ? class_getInstanceMethod(layers, sel_registerName("setRenderTargetArrayLength:")) : NULL;
    if (m) { o_layers = method_getImplementation(m); method_setImplementation(m, (IMP)set_layers); }

    Class drawable = objc_getClass("MTLIOAccelGLDrawable");
    Ivar cfg = drawable ? class_getInstanceVariable(drawable, "_surfaceConfig") : NULL;
    if (!cfg || !objc_getClass("NSCGLSurface") || !objc_getClass("NSOpenGLContext") || !kernel_lacks_gl_drawable())
        return;                              /* 没有 AppKit 就没有窗口；内核有 GL drawable 就用原实现 */
    Method methods[sizeof HOOKS / sizeof *HOOKS];
    for (unsigned i = 0; i < sizeof HOOKS / sizeof *HOOKS; i++) {
        methods[i] = class_getInstanceMethod(objc_getClass(HOOKS[i].cls), sel_registerName(HOOKS[i].sel));
        if (!methods[i] || (HOOKS[i].types && strcmp(method_getTypeEncoding(methods[i]), HOOKS[i].types)))
            return;
    }
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [device newCommandQueue];
    Method commit = class_getInstanceMethod(object_getClass([queue commandBuffer]), sel_registerName("commit"));
    [queue release]; [device release];
    if (!commit || strcmp(method_getTypeEncoding(commit), "v16@0:8")) return;
    g_config = ivar_getOffset(cfg);
    g_surfaces = [[NSMapTable strongToWeakObjectsMapTable] retain];
    g_contexts = [[NSMapTable strongToStrongObjectsMapTable] retain];
    g_drawables = [[NSMapTable strongToWeakObjectsMapTable] retain];
    for (unsigned i = 0; i < sizeof HOOKS / sizeof *HOOKS; i++) {
        *HOOKS[i].orig = method_getImplementation(methods[i]);
        method_setImplementation(methods[i], HOOKS[i].fn);
    }
    o_commit = method_getImplementation(commit);
    method_setImplementation(commit, (IMP)buffer_commit);
}
