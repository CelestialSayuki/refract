/* OpenGL 窗口（NSOpenGLContext 挂到 NSView：SDL、GLFW、Qt、NSOpenGLView…）在 A8X 的 GPU 上显示。
 *
 * 作为 AppleMetalOpenGLRenderer 的依赖加载（ipados.py 在其加载命令末尾追加），只在走 GPU 的 GL 程序里。
 * 手动引用计数（-fno-objc-arc）。
 *
 * macOS 上 CGLSetSurface → gldAttachDrawable 用 -[MTLIOAccelGLDrawable initWithDevice:] 建窗口 drawable：
 * IOAccelGLDrawableCreate → IOServiceOpen(加速器, 类型 9)。iPadOS 的内核驱动（AGXAcceleratorG4G）没有这个
 * user client（0xe00002c7），CGLSetSurface 返回 kCGLBadAddress，窗口全黑（CAOpenGLLayer 不经过这里，不受影响）。
 * 内核在这里做的只是给出两块 IOSurface（序号 0、1，窗口表面大小），渲染器在两块之间交替画。于是：
 *
 * 0. 加载时先试开一次类型 9：只有内核确实没有这个 user client（kIOReturnUnsupported）才启用下面的模拟，
 *    其他机器、其他失败原因一律走原实现。要替换的方法先核对 type encoding，_surfaceConfig 先核对类型编码与占位大小，
 *    对不上就整体不装（setRenderTargetArrayLength: 也在这之后才换）。
 * 1. 模拟的 MTLIOAccelGLDrawable：IOSurface 在这里建，大小取同一表面号的 NSCGLSurface（AppKit 的离屏视图表面，
 *    -size 是像素大小）；lookupIOSurfaceAtIndex: 返回 +1（渲染器会 release）。缓冲数组只在 drawable 状态对象的锁里读写
 *    （主线程 resize 与渲染线程 flush 并发）。
 * 2. 渲染器随后调 gfxIODataBindSurface（libGFXShared，经 GLEngine 给的回调表）让窗口服务器把表面绑到 GPU，
 *    窗口服务器同样要内核 drawable，失败；对模拟 drawable 没有意义，忽略其失败。回调表在渲染器数据段里按
 *    符号名认（函数不导出，dlsym 找不到；dladdr 能从 shared cache 的本地符号表认出，已上机确认），
 *    写之前核对页可写；没找到下次建 drawable 时再找。该函数 5 个参数都在寄存器里，原样转发，不依赖具体类型
 *    （参数含义不明，不能拿来判断画在哪块）。
 * 3. 显示：AppKit 的 -[NSCGLSurface flushRect:] 先向窗口服务器要表面的 GPU 绑定（SLSGetSurfaceBinding），
 *    没有就不出图。改为在 -[NSOpenGLContext flushBuffer] 之后把这一帧的 IOSurface 设成视图 layer 上一个
 *    子 layer 的 contents（AppKit 最终也是交给 Core Animation）。
 *    - 哪块是这一帧：看这个线程上最近几个渲染 pass 的颜色附件（resolve 优先）是不是本 drawable 的某块 IOSurface
 *      （按 IOSurfaceID 比，-[MTLCommandBuffer renderCommandEncoderWithDescriptor:] 处记下）。认不出时（渲染器
 *      改用 blit 拷进表面、或在别的线程编码）退回计数：第 1 帧画在 0 号，之后每次 flushBuffer 交替；每次
 *      setDrawableSurface（建缓冲、resize、重新 attach）与 NSCGLSurface 重新 attach 时归零；认出时计数随之校正。
 *      单缓冲的像素格式只画一块，但不一定是 0 号（上机看到 NSOpenGLView 是 1 号），认不出时才当 0 号。
 *    - 单缓冲的程序（系统屏保 Flurry）只调 glFlush、不调 flushBuffer：命令缓冲在 flushBuffer 之外提交、又画在当前 context
 *      的表面上时，同样等它排上 GPU 就显示（single_frame）。显示的是拷贝，不是那块表面本身：渲染器要等它
 *      不再显示才接着画，单缓冲没有别的表面可换，会永远等下去。可能看到画了一半的一帧，单缓冲本来如此。
 *    - 这一帧的绘制排上 GPU 之后才交给 Core Animation（不撕裂），但不阻塞渲染线程（glFinish 会让 PPSSPP 从 60 帧掉到 37 帧）：
 *      flushBuffer 期间提交的 Metal 命令缓冲挂上 scheduled 回调（同 presentDrawable），这一帧的命令缓冲都已排上 GPU
 *      且 flush 已返回时，在最后一个回调的线程上换上这一帧（帧号只增不减）。不能等主线程，也不能换上旧帧：见 Frame 前的说明。
 *    - 换图（改子 layer 的 contents）在显式 CATransaction 里做，任何线程都可以；挂子 layer 要改 AppKit 的视图树，
 *      只在主线程做。还没挂上时帧先留着（只留最新一帧），排一个主队列任务去挂并换上它；主线程一直不处理主队列时
 *      就一直不出图（不在别的线程碰 AppKit）。视图没有 layer 时（老 SDK 编译的程序）打开 wantsLayer。
 *      子 layer 插在最底（index 0）：在视图自己画的内容之上、子视图的 layer 之下，子视图照常可见。
 *    - context 解绑（clearDrawable、换视图、释放）时：视图的 generation 加一（同步，在调用线程上）、清掉留着的帧，
 *      取下子 layer（contents 立即清空，从视图树移除交给主线程），并删掉 context → 表面号的记录。帧在 flush 时记下
 *      视图的 generation，换图时 generation 已变就丢弃，不会把子 layer 再挂回去（SDL 切全屏、重建窗口时不留冻结画面）。
 *      换图设 contents 在视图锁外（避免与 Core Animation 的锁互等），设完再在锁里复查 generation，解绑恰好夹在中间就
 *      再清空一次；挂子 layer 时 AppKit 可能在同一线程重入 setView:/clearDrawable，挂完同样复查，作废就取下、不显示。
 *      不同线程上的两帧各自设 contents，先后不定，旧帧可能后设上：锁里认领帧号时记下这一帧，设完在锁里看认领的
 *      帧号变没变，变了就由这边补设最新那一帧（同样不在锁里设），直到设上的就是最新的。
 *    - swap interval（CGLSetParameter kCGLCPSwapInterval → setSwapInterval:limit:）：> 0 时在 flushBuffer 返回前
 *      按 60 Hz × interval 限速（iPad Air 2 面板 60 Hz；Core Animation 合成本身不撕裂，这里只是不让程序空转占满 GPU）。
 *      不是真正跟显示器的 vblank 同步。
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
#include <mach/mach.h>
#include <mach-o/getsect.h>
#include <mach/mach.h>
#include <mach/mach_time.h>

typedef struct {                             /* MTLIOAccelGLDrawable 的 _surfaceConfig（前 40 字节；加载时核对） */
    uint64_t window_mode;
    int32_t width, height, sfc_width, sfc_height;
    uint32_t config_bits, status_bits;
    uint64_t texture_ram;
} SurfaceConfig;

/* 模拟 drawable 的状态；只有模拟的 drawable 才有。成员都在 @synchronized(状态对象) 里读写。 */
@interface RefractGLDrawableState : NSObject {
@public
    NSMutableArray *bufs;                    /* 两块 IOSurface */
    NSMutableArray *copies;                  /* 单缓冲：显示用的副本，最久没用的在前（见 copy_for_display） */
    unsigned long frames;                    /* 认不出画在哪块时用的计数（自上次 setDrawableSurface 以来的帧数） */
    int interval;                            /* swap interval */
    uint64_t next;                           /* 限速：下一帧最早何时返回（mach_absolute_time） */
}
@end

@implementation RefractGLDrawableState
- (void)dealloc
{
    [bufs release];
    [copies release];
    [super dealloc];
}
@end

/* 视图上的显示状态。成员都在 @synchronized(视图) 里读写。 */
@interface RefractGLViewState : NSObject {
@public
    CALayer *layer;                          /* 子 layer（持有） */
    unsigned long shown;                     /* 已认领换上的最新帧号（可能还在别的线程上设 contents） */
    id latest;                               /* 帧号为 shown 的那一帧（持有）：旧帧后设上时据此补设 */
    unsigned long gen;                       /* context 每解绑一次加一 */
    id pending;                              /* 子 layer 还没挂上时留着的最新一帧（持有） */
    unsigned long pending_number, pending_gen;
    BOOL attach_queued;                      /* 已排了主队列任务去挂子 layer */
}
@end

@implementation RefractGLViewState
- (void)dealloc
{
    [layer release];
    [latest release];
    [pending release];
    [super dealloc];
}
@end

static const void *kState = &kState;         /* drawable → RefractGLDrawableState */
static const void *kViewState = &kViewState; /* 视图 → RefractGLViewState */
static ptrdiff_t g_config;
static NSMapTable *g_surfaces;               /* 表面号 → NSCGLSurface（弱） */
static NSMapTable *g_contexts;               /* CGLContextObj → 表面号，单缓冲的再加 SINGLE（C 接口，键是裸指针，不每帧建 NSValue） */
#define SINGLE (1ul << 32)
static NSMapTable *g_drawables;              /* 表面号 → 模拟 drawable（弱） */

/* 关联对象一律 nonatomic：取的时候不 retain/autorelease（渲染线程不一定有 autorelease pool） */
static RefractGLDrawableState *state_of(id drawable) { return objc_getAssociatedObject(drawable, kState); }

static RefractGLViewState *view_state(id view, BOOL create)   /* 调用方持有 @synchronized(view) */
{
    RefractGLViewState *vs = objc_getAssociatedObject(view, kViewState);
    if (!vs && create) {
        vs = [[RefractGLViewState alloc] init];
        objc_setAssociatedObject(view, kViewState, vs, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        [vs release];                        /* 关联对象持有 */
    }
    return vs;
}

static BOOL context_sid(void *ctx, unsigned *sid, BOOL *single)  /* 调用方持有 @synchronized(g_surfaces) */
{
    void *key = NULL, *value = NULL;
    if (!ctx || !NSMapMember(g_contexts, ctx, &key, &value)) return NO;
    *sid = (unsigned)(uintptr_t)value;
    *single = ((uintptr_t)value & SINGLE) != 0;
    return YES;
}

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

/* _surfaceConfig 的布局核对：前五个成员是 8、4、4、4、4 字节的整数（不管有无符号），且这个 ivar 到下一个 ivar
 * （或实例末尾）至少有 sizeof(SurfaceConfig) 字节——memset/写入不会越过它。类型编码里结构成员可能带 "名字"。 */
static int scalar_size(char c)
{
    switch (c) {
    case 'c': case 'C': case 'B': return 1;
    case 's': case 'S': return 2;
    case 'i': case 'I': case 'f': return 4;
    case 'l': case 'L': case 'q': case 'Q': case 'd': return 8;
    default: return 0;
    }
}

static BOOL config_layout_ok(Class cls, Ivar cfg)
{
    static const int expect[] = {8, 4, 4, 4, 4};
    const char *p = ivar_getTypeEncoding(cfg);
    if (!p || *p != '{') return NO;
    p = strchr(p, '=');
    if (!p) return NO;
    p++;
    for (unsigned i = 0; i < sizeof expect / sizeof *expect; i++) {
        if (*p == '"') {                     /* 成员名 */
            p = strchr(p + 1, '"');
            if (!p) return NO;
            p++;
        }
        if (scalar_size(*p) != expect[i] || *p == 'f' || *p == 'd') return NO;
        p++;
    }
    ptrdiff_t start = ivar_getOffset(cfg), end = (ptrdiff_t)class_getInstanceSize(cls);
    unsigned count = 0;
    Ivar *list = class_copyIvarList(cls, &count);
    for (unsigned i = 0; i < count; i++) {
        ptrdiff_t at = ivar_getOffset(list[i]);
        if (at > start && at < end) end = at;
    }
    free(list);
    return end - start >= (ptrdiff_t)sizeof(SurfaceConfig);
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
    if (!r) return nil;
    RefractGLDrawableState *st = [[RefractGLDrawableState alloc] init];
    st->bufs = [[NSMutableArray alloc] init];
    st->copies = [[NSMutableArray alloc] init];
    objc_setAssociatedObject(r, kState, st, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    [st release];                            /* 关联对象持有 */
    patch_bind_callback();
    return r;
}

static IOSurfaceRef new_surface(size_t w, size_t h)
{
    NSDictionary *p = @{(id)kIOSurfaceWidth: @(w), (id)kIOSurfaceHeight: @(h), (id)kIOSurfaceBytesPerElement: @4,
                        (id)kIOSurfacePixelFormat: @((uint32_t)'BGRA')};
    return IOSurfaceCreate((CFDictionaryRef)p);
}

static int drawable_set(id self, SEL cmd, unsigned sid, unsigned long mode, unsigned depth, unsigned face, unsigned level,
                        unsigned vol, unsigned fixed, unsigned scale, unsigned sw, unsigned sh)
{
    RefractGLDrawableState *st = state_of(self);
    if (!st)
        return ((int (*)(id, SEL, unsigned, unsigned long, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned))
                o_set)(self, cmd, sid, mode, depth, face, level, vol, fixed, scale, sw, sh);
    @autoreleasepool {
        id surface;
        @synchronized(g_surfaces) { surface = [[g_surfaces objectForKey:@(sid)] retain]; }
        CGSize size = surface ? ((CGSize (*)(id, SEL))objc_msgSend)(surface, sel_registerName("size")) : CGSizeMake(sw, sh);
        [surface release];
        int w = (int)size.width, h = (int)size.height;
        if (w <= 0 || h <= 0) return 0;
        SurfaceConfig *cfg = (SurfaceConfig *)((char *)self + g_config);
        @synchronized(st) {
            if (cfg->width != w || cfg->height != h || !st->bufs.count) {
                [st->bufs removeAllObjects];
                [st->copies removeAllObjects];
                for (int i = 0; i < 2; i++) {
                    IOSurfaceRef s = new_surface(w, h);
                    if (s) { [st->bufs addObject:(id)s]; CFRelease(s); }
                }
            }
            st->frames = 0;                  /* 渲染器（重新）接上表面后从 0 号开始画；认得出画在哪块时会再校正 */
            cfg->window_mode = mode;
            cfg->width = cfg->sfc_width = w;
            cfg->height = cfg->sfc_height = h;
            cfg->texture_ram = (uint64_t)w * h * 4 * 2;
        }
        @synchronized(g_surfaces) { [g_drawables setObject:self forKey:@(sid)]; }
    }
    return 0;
}

static id drawable_lookup(id self, SEL cmd, unsigned long i)
{
    RefractGLDrawableState *st = state_of(self);
    if (!st) return ((id (*)(id, SEL, unsigned long))o_lookup)(self, cmd, i);
    id r = nil;
    @synchronized(st) {
        if (i < st->bufs.count)
            r = [[st->bufs objectAtIndex:i] retain];   /* +1：和内核给的一样，渲染器会 release */
    }
    return r;
}

static int drawable_clear(id self, SEL cmd)
{
    RefractGLDrawableState *st = state_of(self);
    if (!st) return ((int (*)(id, SEL))o_clear)(self, cmd);
    @synchronized(st) {
        [st->bufs removeAllObjects];
        [st->copies removeAllObjects];
        st->frames = 0;
        st->next = 0;
        memset((char *)self + g_config, 0, sizeof(SurfaceConfig));
    }
    return 0;
}

static int drawable_interval(id self, SEL cmd, int interval, int limit)
{
    RefractGLDrawableState *st = state_of(self);
    if (!st) return ((int (*)(id, SEL, int, int))o_interval)(self, cmd, interval, limit);
    @synchronized(st) {
        st->interval = interval > 0 ? interval : 0;
        st->next = 0;
    }
    return 0;
}

static int drawable_rect(id self, SEL cmd, unsigned x, unsigned y, unsigned w, unsigned h)
{ return state_of(self) ? 0 : ((int (*)(id, SEL, unsigned, unsigned, unsigned, unsigned))o_rect)(self, cmd, x, y, w, h); }

static void drawable_dealloc(id self, SEL cmd)
{
    if (!state_of(self)) { ((void (*)(id, SEL))o_dealloc)(self, cmd); return; }
    objc_removeAssociatedObjects(self);
    struct objc_super super = {self, [NSObject class]};
    ((void (*)(struct objc_super *, SEL))objc_msgSendSuper)(&super, cmd);   /* 没有内核引用，不调 IOAccelGLDrawableRelease */
}

/* --- 3a. 这一帧画在哪块：记下本线程最近几个渲染 pass 的目标 IOSurface --- */
#define TARGETS 4
static __thread uint32_t t_targets[TARGETS];
static __thread unsigned t_target_count;
static IMP o_encoder;

static IOSurfaceRef texture_surface(id<MTLTexture> texture)
{
    if (!texture) return NULL;
    IOSurfaceRef s = texture.iosurface;
    if (!s && texture.parentTexture) s = texture.parentTexture.iosurface;
    return s;
}

static id buffer_encoder(id self, SEL cmd, MTLRenderPassDescriptor *desc)
{
    if (desc) {
        @autoreleasepool {
            MTLRenderPassColorAttachmentDescriptor *color = [desc.colorAttachments objectAtIndexedSubscript:0];
            IOSurfaceRef s = texture_surface(color.resolveTexture);
            if (!s) s = texture_surface(color.texture);
            uint32_t sid = s ? IOSurfaceGetID(s) : 0;
            if (sid && (!t_target_count || t_targets[(t_target_count - 1) % TARGETS] != sid))
                t_targets[t_target_count++ % TARGETS] = sid;
        }
    }
    return ((id (*)(id, SEL, id))o_encoder)(self, cmd, desc);
}

static NSUInteger rendered_index(NSArray *bufs)   /* 调用方持有 drawable 状态的锁；认不出返回 NSNotFound */
{
    unsigned n = t_target_count < TARGETS ? t_target_count : TARGETS;
    for (unsigned k = 0; k < n; k++) {
        uint32_t sid = t_targets[(t_target_count - 1 - k) % TARGETS];
        for (NSUInteger i = 0; i < bufs.count; i++)
            if (IOSurfaceGetID((IOSurfaceRef)[bufs objectAtIndex:i]) == sid)
                return i;
    }
    return NSNotFound;
}

/* --- 3b. AppKit：表面号、上下文与显示 --- */
static IMP o_attach, o_flush, o_ctx_clear, o_ctx_setview, o_ctx_dealloc;

static void on_main(dispatch_block_t block)
{
    if ([NSThread isMainThread]) block();
    else dispatch_async(dispatch_get_main_queue(), block);
}

/* 改子 layer 的 contents：显式 CATransaction、不带动画，任何线程都可以。frame 为 nil 即清空。 */
static void set_contents(CALayer *layer, id frame)
{
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    if (frame) layer.frame = layer.superlayer.bounds;
    layer.contents = frame;
    /* Core Animation 认同一块 IOSurface 时会用缓存的旧内容（GPU 写入不改 IOSurface 的 seed）：告诉它内容变了。
     * 不用 IOSurfaceLock 改 seed：它会等 GPU，而这里可能正是 Metal 的回调线程，会互相等死。 */
    if (frame && [layer respondsToSelector:@selector(setContentsChanged)])
        ((void (*)(id, SEL))objc_msgSend)(layer, @selector(setContentsChanged));
    [CATransaction commit];
}

/* 在视图的 layer 上挂子 layer：只在主线程（动 AppKit 的视图树）；调用方持有 @synchronized(view)。
 * 取/建视图 layer、插子 layer 都会进 AppKit / Core Animation，它们可能在同一线程上重入本文件的钩子
 * （setView:/clearDrawable → forget_context 让 generation 加一；或嵌套的 flushBuffer → show 先挂好了子 layer）。
 * @synchronized 可重入，挡不住同线程重入，所以每次出 AppKit 后都复查：generation 变了就不挂（挂了就取下）、返回 nil；
 * 嵌套调用已经挂好就用那一个，不重复挂。 */
static CALayer *attach(id view, RefractGLViewState *vs)
{
    if (vs->layer) return vs->layer;
    if (![NSThread isMainThread]) return nil;
    unsigned long gen = vs->gen;
    CALayer *host = ((CALayer *(*)(id, SEL))objc_msgSend)(view, sel_registerName("layer"));
    if (!host && vs->gen == gen && !vs->layer) {   /* 老 SDK 编译的程序：视图默认没有 layer */
        ((void (*)(id, SEL, BOOL))objc_msgSend)(view, sel_registerName("setWantsLayer:"), YES);
        host = ((CALayer *(*)(id, SEL))objc_msgSend)(view, sel_registerName("layer"));
    }
    if (vs->gen != gen) return nil;          /* 取 layer 期间 context 解绑/换了视图 */
    if (vs->layer) return vs->layer;         /* 嵌套调用已经挂好 */
    if (!host) return nil;
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    CALayer *layer = [[CALayer alloc] init];  /* +1，由 vs->layer 持有（或下面取下时释放） */
    layer.contentsGravity = kCAGravityResize;
    layer.frame = host.bounds;
    [host insertSublayer:layer atIndex:0];   /* 最底：子视图的 layer 在它上面 */
    [CATransaction commit];
    if (vs->gen != gen || vs->layer) {       /* 插入/提交期间又重入：这一层作废，取下 */
        [CATransaction begin];
        [CATransaction setDisableActions:YES];
        [layer removeFromSuperlayer];
        [CATransaction commit];
        [layer release];
        return vs->gen != gen ? nil : vs->layer;
    }
    vs->layer = layer;
    return layer;
}

static void show(id view, id frame, unsigned long number, unsigned long gen);

static void attach_pending(id view)          /* 主线程 */
{
    id frame = nil;
    unsigned long number = 0, gen = 0;
    @synchronized(view) {
        RefractGLViewState *vs = view_state(view, NO);
        if (!vs) return;
        vs->attach_queued = NO;
        frame = vs->pending;                 /* 接过持有 */
        vs->pending = nil;
        number = vs->pending_number;
        gen = vs->pending_gen;
        vs->pending_number = 0;
    }
    if (frame) show(view, frame, number, gen);   /* 主线程：挂上子 layer 再换图；generation 已变则丢弃 */
    [frame release];
}

/* 换图：任何线程都可以（显式 CATransaction 下改 CALayer 属性是线程安全的）。帧号只增不减，generation 不符的丢弃。
 * 子 layer 还没挂上：主线程上就地挂；别的线程上留下这一帧（只留最新的），排主队列任务去挂。
 * 设 contents 不在视图锁里做（提交 CATransaction 要拿 Core Animation 的全局锁，主线程可能拿着它回调进来要视图锁，
 * 会互相等死），于是 forget_context 可能夹在"锁里检查"与"设 contents"之间：它清空 contents、把子 layer 交给主线程摘下，
 * 这边随后又把这一帧设上去，旧帧就留在（还没摘下的）子 layer 上。所以设完之后在视图锁里复查：generation 变了或
 * 子 layer 已被取下，就再清空一次。forget_context 的 generation 加一与清空之间是先后关系：复查先拿到锁，说明清空
 * 排在这边设图之后；后拿到锁，就由这边清空——两种顺序最后都是空的。
 * 帧的先后同理：锁里检查帧号只保证认领的顺序，两个线程锁外设 contents 的顺序不定，更新的一帧可能先设上、被这边的
 * 旧帧盖掉。认领时把这一帧记进 vs->latest；设完在复查的同一把锁里比较：vs->shown 还是这一帧的帧号，说明之后没有
 * 更新的帧认领（有的话它会在这之后自己设上），这边设上的就是最新的；变了（只会变大），就取 latest 补设，再比较，
 * 直到相等。最后一次设 contents 的线程，其复查一定看到 shown 等于它设上的帧号（否则它还会再设一次），所以最终
 * 显示的总是最新认领的帧。帧号每轮严格增大，循环必然结束。 */
static void show(id view, id frame, unsigned long number, unsigned long gen)
{
    if (!view || !frame) return;
    BOOL main = [NSThread isMainThread], queue = NO;
    CALayer *layer = nil;
    id old = nil;
    @autoreleasepool {
        @synchronized(view) {
            RefractGLViewState *vs = view_state(view, YES);
            if (gen != vs->gen) return;      /* 提交之后 context 解绑/换了视图：不显示，也不把子 layer 挂回去 */
            if (number <= vs->shown) return; /* 不回退到旧帧：渲染器要等旧帧的 IOSurface 不再显示才往里画 */
            layer = vs->layer;
            if (!layer && main) {
                layer = attach(view, vs);
                /* attach 里 AppKit 可能重入：generation 变了（解绑/换视图）或嵌套的 show 已换上更新的帧，这一帧丢弃 */
                if (gen != vs->gen || number <= vs->shown) return;
            }
            if (!layer) {
                if (main) return;            /* 视图拿不到 layer：丢弃这一帧 */
                if (number > vs->pending_number) {
                    [frame retain];
                    [vs->pending release];
                    vs->pending = frame;
                    vs->pending_number = number;
                    vs->pending_gen = gen;
                }
                if (!vs->attach_queued) vs->attach_queued = queue = YES;
            } else {
                vs->shown = number;
                old = vs->latest;            /* 锁外释放 */
                vs->latest = [frame retain];
                [layer retain];
            }
        }
        [old release];
        if (queue) {
            [view retain];
            dispatch_async(dispatch_get_main_queue(), ^{ attach_pending(view); [view release]; });
        }
        if (!layer) return;
        [frame retain];                      /* 循环里 frame 一直是这边持有的一份，换成补设的帧时释放 */
        for (;;) {
            set_contents(layer, frame);
            id next = nil;
            BOOL stale;
            @synchronized(view) {            /* 复查（见上）：context 解绑了就清空；有更新的帧认领了就补设它 */
                RefractGLViewState *vs = view_state(view, NO);
                stale = !vs || gen != vs->gen || vs->layer != layer;
                if (!stale && vs->shown != number) {
                    next = [vs->latest retain];
                    number = vs->shown;
                }
            }
            [frame release];
            frame = next;
            if (stale) { set_contents(layer, nil); break; }
            if (!frame) break;
        }
        [layer release];
    }
}

static unsigned long view_generation(id view)
{
    @synchronized(view) { return view_state(view, YES)->gen; }
}

/* 一帧：flushBuffer 期间（本线程）提交的命令缓冲都挂"已排上 GPU"（scheduled）回调，计数归零时（flush 已返回且这些
 * 命令缓冲都已排上）在归零的线程上换上这一帧。和 Metal 的 presentDrawable 一样按 scheduled 换：GPU 按排上的顺序执行，
 * 窗口服务器之后的合成排在这一帧的绘制之后，不会读到没画完的；按 completed 换会让渲染器多等（PPSSPP 60 → 42 帧）。必须换上最新这一帧：渲染器只有两块 IOSurface，要等上一块不再显示才往里画；换上旧帧
 * （或等主线程——SDL 等的主线程正卡在 flush 里等这块）会互相等死。
 * surface 在 flush 返回后才定（要看 flush 期间编码的渲染 pass）；flush 自己那一份计数在那之后才放，回调线程看得到。 */
typedef struct { atomic_int pending; id view, surface; unsigned long number, gen; } Frame;

static void frame_release(Frame *f)          /* 计数归零的一方换图并释放 */
{
    if (atomic_fetch_sub(&f->pending, 1) != 1) return;
    show(f->view, f->surface, f->number, f->gen);
    [f->view release]; [f->surface release];
    free(f);
}

static __thread Frame *flushing;
static IMP o_commit;
static atomic_ulong g_numbers;               /* 全进程递增的帧号 */

#define COPIES 4
/* 单缓冲只有一块表面，渲染器每次 flush 都要等它不再显示（IOSurfaceIsInUse）才接着画：直接显示它就永远等下去。
 * 所以在这个命令缓冲末尾把它拷进另一块，显示那一块。返回 +1，不行时返回 NULL（这一帧不显示）。调用方持有 st 的锁。 */
static id copy_for_display(id<MTLCommandBuffer> commands, RefractGLDrawableState *st, IOSurfaceRef from)
{
    size_t w = IOSurfaceGetWidth(from), h = IOSurfaceGetHeight(from);
    IOSurfaceRef to = NULL;
    /* 取表面与拷贝之间窗口可能改了大小，留下尺寸不对的副本：扔掉，否则每帧都挑中它、都拷不成 */
    for (NSUInteger i = st->copies.count; i--;) {
        IOSurfaceRef s = (IOSurfaceRef)[st->copies objectAtIndex:i];
        if (IOSurfaceGetWidth(s) != w || IOSurfaceGetHeight(s) != h) [st->copies removeObjectAtIndex:i];
    }
    for (id s in st->copies)
        if (!IOSurfaceIsInUse((IOSurfaceRef)s)) { to = (IOSurfaceRef)CFRetain(s); break; }
    if (!to && st->copies.count < COPIES) to = new_surface(w, h);
    if (!to && st->copies.count) to = (IOSurfaceRef)CFRetain([st->copies objectAtIndex:0]);   /* 都在用：宁可撕裂也不等 */
    if (!to) return nil;
    MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:w height:h mipmapped:NO];
    d.usage = MTLTextureUsageShaderRead;
    id<MTLTexture> a = [commands.device newTextureWithDescriptor:d iosurface:from plane:0];
    id<MTLTexture> b = [commands.device newTextureWithDescriptor:d iosurface:to plane:0];
    id<MTLBlitCommandEncoder> blit = a && b ? [commands blitCommandEncoder] : nil;
    if (!blit) {
        [a release]; [b release]; CFRelease(to);
        return nil;
    }
    [blit copyFromTexture:a sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(w, h, 1)
                toTexture:b destinationSlice:0 destinationLevel:0 destinationOrigin:MTLOriginMake(0, 0, 0)];
    [blit endEncoding];
    IOSurfaceIncrementUseCount(to);          /* 画完之前算在用，下一帧不会挑它；渲染器的命令缓冲不持有纹理，也留到那时 */
    CFRetain(to);
    [commands addCompletedHandler:^(id<MTLCommandBuffer> done) {
        IOSurfaceDecrementUseCount(to);
        CFRelease(to);
        [a release]; [b release];
    }];
    [st->copies removeObject:(id)to];        /* 挪到最后 */
    [st->copies addObject:(id)to];
    return (id)to;
}

/* flushBuffer 之外提交的命令缓冲：当前 context 是单缓冲、画的又是它的表面，就返回要显示的一帧（计数 1，由命令缓冲的
 * 回调释放），否则返回 NULL。双缓冲的 t_targets 留给 flushBuffer 用，不能清。 */
static Frame *single_frame(id commands)
{
    if (!t_target_count) return NULL;
    Frame *f = NULL;
    @autoreleasepool {
        void *ctx = CGLGetCurrentContext();
        unsigned sid;
        BOOL single = NO;
        id drawable = nil, surface = nil, view = nil;
        @synchronized(g_surfaces) {
            if (context_sid(ctx, &sid, &single) && single) drawable = [[g_drawables objectForKey:@(sid)] retain];
        }
        RefractGLDrawableState *st = drawable ? state_of(drawable) : nil;
        if (st) @synchronized(st) {
            NSUInteger index = rendered_index(st->bufs);
            if (index < st->bufs.count) surface = [[st->bufs objectAtIndex:index] retain];
        }
        if (surface) {
            id context = ((id (*)(id, SEL))objc_msgSend)((id)objc_getClass("NSOpenGLContext"), sel_registerName("currentContext"));
            if (context && ((void *(*)(id, SEL))objc_msgSend)(context, sel_registerName("CGLContextObj")) == ctx)
                view = ((id (*)(id, SEL))objc_msgSend)(context, sel_registerName("view"));
        }
        id shown = nil;
        if (view) @synchronized(st) { shown = copy_for_display(commands, st, (IOSurfaceRef)surface); }
        [drawable release];
        if (shown && !(f = calloc(1, sizeof *f))) [shown release];
        if (f) {
            atomic_init(&f->pending, 1);
            f->view = [view retain];
            f->surface = shown;              /* 接过持有 */
            f->gen = view_generation(view);
            f->number = atomic_fetch_add(&g_numbers, 1) + 1;
            t_target_count = 0;
        }
        [surface release];
    }
    return f;
}

static void buffer_commit(id self, SEL cmd)
{
    Frame *f = flushing;
    if (f)
        atomic_fetch_add(&f->pending, 1);
    else
        f = single_frame(self);
    if (f) {
        ((void (*)(id, SEL, void (^)(id)))objc_msgSend)(self, sel_registerName("addScheduledHandler:"), ^(id buffer) {
            frame_release(f);
        });
    }
    ((void (*)(id, SEL))o_commit)(self, cmd);
}

static BOOL surface_attach(id self, SEL cmd, void *ctx)
{
    @autoreleasepool {
        unsigned sid = ((unsigned (*)(id, SEL))objc_msgSend)(self, sel_registerName("surfaceID"));
        id drawable = nil;
        CGLPixelFormatObj format = ctx ? CGLGetPixelFormat(ctx) : NULL;
        GLint twin = 1;                      /* 问不出来就当双缓冲，只在 flushBuffer 时显示 */
        if (format && CGLDescribePixelFormat(format, 0, kCGLPFADoubleBuffer, &twin)) twin = 1;
        @synchronized(g_surfaces) {
            [g_surfaces setObject:self forKey:@(sid)];
            if (ctx) NSMapInsert(g_contexts, ctx, (void *)(sid | (twin ? 0 : SINGLE)));
            drawable = [[g_drawables objectForKey:@(sid)] retain];
        }
        RefractGLDrawableState *st = drawable ? state_of(drawable) : nil;
        if (st) @synchronized(st) { st->frames = 0; }    /* 重新 attach：渲染器从 0 号重新开始 */
        [drawable release];
    }
    return ((BOOL (*)(id, SEL, void *))o_attach)(self, cmd, ctx);
}

/* context 解绑：删记录；视图的 generation 加一（在途帧作废）、清掉留着的帧、取下子 layer */
static void forget_context(id context)
{
    void *ctx = ((void *(*)(id, SEL))objc_msgSend)(context, sel_registerName("CGLContextObj"));
    if (ctx) @synchronized(g_surfaces) { NSMapRemove(g_contexts, ctx); }
    id view = [((id (*)(id, SEL))objc_msgSend)(context, sel_registerName("view")) retain];
    if (!view) return;
    CALayer *layer = nil;
    id frame = nil, latest = nil;
    @synchronized(view) {
        RefractGLViewState *vs = view_state(view, YES);
        vs->gen++;
        vs->shown = 0;
        latest = vs->latest;                 /* 接过持有，锁外释放 */
        vs->latest = nil;
        frame = vs->pending;
        vs->pending = nil;
        vs->pending_number = 0;
        layer = vs->layer;                   /* 接过持有 */
        vs->layer = nil;
    }
    [latest release];
    [frame release];
    if (layer) {
        /* 立刻不再显示这两块 IOSurface（改 contents 任何线程都可以）；与之并发、刚设上旧帧的 show 会在复查时再清空一次 */
        set_contents(layer, nil);
        on_main(^{ [layer removeFromSuperlayer]; [layer release]; });
    }
    [view release];
}

/* swap interval > 0：按 60 Hz × interval 限速（见文件头） */
static void pace(RefractGLDrawableState *st)
{
    static mach_timebase_info_data_t timebase;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ mach_timebase_info(&timebase); });
    uint64_t now = mach_absolute_time(), due = 0, period;
    @synchronized(st) {
        if (st->interval <= 0 || !timebase.numer) return;
        period = (uint64_t)st->interval * (1000000000ull / 60) * timebase.denom / timebase.numer;
        due = st->next;
        if (!due || now > due + period) due = now;   /* 第一帧或已经落后一帧以上：从现在重新起算，不追帧 */
        st->next = due + period;
    }
    if (due > now) mach_wait_until(due);
}

static void context_flush(id self, SEL cmd)
{
    @autoreleasepool {
        void *ctx = ((void *(*)(id, SEL))objc_msgSend)(self, sel_registerName("CGLContextObj"));
        id drawable = nil;
        BOOL single = NO;
        @synchronized(g_surfaces) {
            unsigned sid;
            if (context_sid(ctx, &sid, &single)) drawable = [[g_drawables objectForKey:@(sid)] retain];
        }
        RefractGLDrawableState *st = drawable ? state_of(drawable) : nil;
        BOOL ready = NO;
        if (st && !single) @synchronized(st) { ready = st->bufs.count != 0; }
        id view = ready ? [((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("view")) retain] : nil;
        Frame *f = ready ? calloc(1, sizeof *f) : NULL;
        if (!f) {                            /* 不是模拟的 drawable、还没有缓冲，或内存不够（这一帧不显示）；单缓冲由 single_frame 显示 */
            ((void (*)(id, SEL))o_flush)(self, cmd);
            t_target_count = 0;
            if (st && single) pace(st);
            [view release];
            [drawable release];
            return;
        }
        atomic_init(&f->pending, 1);         /* 这一份由 flush 返回后释放 */
        f->view = [view retain];
        f->gen = view ? view_generation(view) : 0;
        f->number = atomic_fetch_add(&g_numbers, 1) + 1;
        flushing = view ? f : NULL;
        ((void (*)(id, SEL))o_flush)(self, cmd);
        flushing = NULL;
        @synchronized(st) {
            NSUInteger count = st->bufs.count;
            if (count) {
                NSUInteger index = rendered_index(st->bufs);
                if (index == NSNotFound) index = st->frames % count;
                st->frames = index + 1;      /* 计数跟上认出来的那块 */
                f->surface = [[st->bufs objectAtIndex:index] retain];   /* 快照：之后 resize 换掉缓冲也不受影响 */
            }
        }
        t_target_count = 0;
        if (view) frame_release(f);          /* 没有提交命令缓冲时就在这里换 */
        else { [f->surface release]; free(f); }   /* 没有视图：不可能有回调挂上（flushing 只在有视图时用到） */
        pace(st);
        [view release];
        [drawable release];
    }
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

static BOOL types_are(Method m, const char *types) { return m && !strcmp(method_getTypeEncoding(m), types); }

/* ---- BC（S3TC/RGTC）的块大小 ----
 * 渲染器照样向程序报 GL_EXT_texture_compression_s3tc / rgtc；纹理由 agx_shim.c 换成不压缩的格式、上传时解码（见 agx_bc.c）。
 * 但它按 Metal 的 MTLPixelFormatGetInfoForDevice / MTLGetTextureLevelInfoForDeviceWithOptions 算暂存缓冲的大小，A8X 不支持 BC，
 * 两个都答 0（上机实测），缓冲分配得太小，拷贝写出界，程序崩在别处。这里只在渲染器自己的导入表里换掉这两个指针，
 * 其他代码看到的 Metal 不变。 */
typedef struct { uint64_t v[7]; } FormatInfo;           /* [0] 名字，[1] 标志，[3] 块字节数，[4]-[6] 块宽高深（低/高 32 位各半） */
typedef struct { uint64_t v[13]; } LevelInfo;
static FormatInfo (*o_format_info)(id, NSUInteger);
static FormatInfo (*generic_format_info)(NSUInteger);
static LevelInfo (*o_level_info)(id, NSUInteger, NSUInteger, NSUInteger, NSUInteger, NSUInteger, NSUInteger, uint32_t);

static BOOL is_bc(NSUInteger format) { return (format >= 130 && format <= 135) || (format >= 140 && format <= 143); }
static FormatInfo bc_format_info(id device, NSUInteger format)
{
    if (!is_bc(format)) return o_format_info(device, format);
    FormatInfo info = generic_format_info(format);       /* 不问设备的版本：块大小是对的 */
    info.v[1] |= 4;                                      /* 与 Mac 上的回答一致：可过滤 */
    return info;
}
static LevelInfo bc_level_info(id device, NSUInteger format, NSUInteger w, NSUInteger h, NSUInteger d, NSUInteger a, NSUInteger b,
                               uint32_t options)
{
    if (is_bc(format))                                   /* 换成 A8X 支持、同样 4x4 一块且字节数相同的格式去问：EAC_R11 8 字节，ASTC_4x4 16 字节 */
        format = format <= 131 || format == 140 || format == 141 ? MTLPixelFormatEAC_R11Unorm : MTLPixelFormatASTC_4x4_LDR;
    return o_level_info(device, format, w, h, d, a, b, options);
}

static unsigned rebind(const struct mach_header_64 *mh, const char *section, void *from, void *to)
{
    unsigned long size = 0, n = 0;
    void **slot = (void **)getsectiondata(mh, "__DATA_CONST", section, &size);
    for (unsigned long i = 0; slot && i < size / sizeof *slot; i++) {
        if (slot[i] != from) continue;
        vm_address_t page = (vm_address_t)&slot[i] & ~(vm_address_t)(vm_page_size - 1);
        if (vm_protect(mach_task_self(), page, vm_page_size, NO, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY)) continue;
        slot[i] = to, n++;
        vm_protect(mach_task_self(), page, vm_page_size, NO, VM_PROT_READ);
    }
    return n;
}
/* ---- GL_BGRA + GL_UNSIGNED_INT_8_8_8_8（内存里依次 A、R、G、B）----
 * 渲染器的格式表给它配了 Metal 的 84 号格式（没公开的 ARGB8Unorm），A8X 的驱动不认，纹理建不出来，画成不透明的黑
 * （ImageKit 的按钮图就是这样传的：照片亭缩略图上的删除叉）。把表里这一行换成 BGRA8 那行，渲染器发现上传的字节顺序不同，
 * 会照它对别的格式的做法在上传时转换；采样、改写、读回、画进这张纹理都和 Mac 一致。
 * 没有改成 RGBA8 加换通道视图：那样上传不用转换，但往纹理里画时通道是乱的。
 * 每行 40 字节：…、GL 格式、GL 类型、两个标志、Metal 格式、0、通道顺序、能力。按内容找，不写死偏移；对不上就不动。 */
static void fix_argb(const struct mach_header_64 *mh)
{
    static const uint32_t ARGB[7] = {0x80E1, 0x8035, 0, 0, 84, 0, 0x05040302}, BGRA[7] = {0x80E1, 0x1401, 0, 0, 80, 0, 0x05040302};
    unsigned long size = 0;
    uint32_t *words = (uint32_t *)getsectiondata(mh, "__DATA_CONST", "__const", &size), *row = NULL, *model = NULL;
    for (unsigned long i = 0; words && i + 8 <= size / 4; i++) {
        uint32_t **found = !memcmp(words + i, ARGB, sizeof ARGB) ? &row : !memcmp(words + i, BGRA, sizeof BGRA) ? &model : NULL;
        if (!found) continue;
        if (*found) return;                              /* 不止一行：不是认识的那张表 */
        *found = words + i;
    }
    if (!row || !model) return;
    vm_address_t page = (vm_address_t)row & ~(vm_address_t)(vm_page_size - 1);
    vm_size_t length = (((vm_address_t)(row + 8) - page) + vm_page_size - 1) & ~(vm_size_t)(vm_page_size - 1);
    if (vm_protect(mach_task_self(), page, length, NO, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY)) return;
    memcpy(row, model, 8 * sizeof *row);
    vm_protect(mach_task_self(), page, length, NO, VM_PROT_READ);
}

/* 立方体贴图：没开 GL_TEXTURE_CUBE_MAP_SEAMLESS 时，渲染器把它换成 2D 数组视图绑给 texturecube 的着色器，靠较新 GPU 的采样器
 * （forceSeamsOnCubemapFiltering）按面取。A8X 没有这个功能，方向的 xy 被当成 2D 坐标，六个面全错（天空盒、反射）。让渲染器一律按
 * 无缝处理（它自己的开关），差别只在面与面交界处的过滤。渲染器第一次用采样器时才读这个变量，这里已经够早。 */
static void install_a8x_fixes(void)
{
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        SEL ask = sel_registerName("refractDecodesBC");      /* 问这一次同时让 agx_shim.c 开始记缓冲间拷贝 */
        BOOL decodes = [device respondsToSelector:ask] && ((BOOL (*)(id, SEL))objc_msgSend)(device, ask);
        [device release];
        if (!decodes) return;                            /* 没有解码（不是 A8X，或 agx_shim 没装上）：报了块大小也没用 */
    }
    setenv("GLD_FORCE_SEAMLESS_CUBEMAP", "1", 0);
    o_format_info = dlsym(RTLD_DEFAULT, "MTLPixelFormatGetInfoForDevice");
    generic_format_info = dlsym(RTLD_DEFAULT, "MTLPixelFormatGetInfo");
    o_level_info = dlsym(RTLD_DEFAULT, "MTLGetTextureLevelInfoForDeviceWithOptions");
    if (!o_format_info || !generic_format_info || !o_level_info) return;
    for (uint32_t i = 0; i < _dyld_image_count(); i++) {
        const char *name = _dyld_get_image_name(i);
        if (!name || !strstr(name, "/AppleMetalOpenGLRenderer") || strstr(name, "refract-")) continue;
        const struct mach_header_64 *mh = (const void *)_dyld_get_image_header(i);
        const char *sections[] = {"__auth_got", "__got"};
        for (int s = 0; s < 2; s++) {
            rebind(mh, sections[s], (void *)o_level_info, (void *)bc_level_info);
            rebind(mh, sections[s], (void *)o_format_info, (void *)bc_format_info);
        }
        fix_argb(mh);
        return;
    }
}

__attribute__((constructor)) static void init(void)
{
    install_a8x_fixes();
    Class drawable = objc_getClass("MTLIOAccelGLDrawable");
    Ivar cfg = drawable ? class_getInstanceVariable(drawable, "_surfaceConfig") : NULL;
    if (!cfg || !config_layout_ok(drawable, cfg) || !objc_getClass("NSCGLSurface") || !objc_getClass("NSOpenGLContext") ||
        !kernel_lacks_gl_drawable())
        return;                              /* 没有 AppKit 就没有窗口；内核有 GL drawable 就用原实现 */
    Method methods[sizeof HOOKS / sizeof *HOOKS];
    for (unsigned i = 0; i < sizeof HOOKS / sizeof *HOOKS; i++) {
        methods[i] = class_getInstanceMethod(objc_getClass(HOOKS[i].cls), sel_registerName(HOOKS[i].sel));
        if (!methods[i] || (HOOKS[i].types && strcmp(method_getTypeEncoding(methods[i]), HOOKS[i].types)))
            return;
    }
    Method commit = NULL, encoder = NULL;
    @autoreleasepool {                       /* dyld 初始化器里没有外层 autorelease pool */
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        id<MTLCommandQueue> queue = [device newCommandQueue];
        Class buffer = object_getClass([queue commandBuffer]);
        commit = buffer ? class_getInstanceMethod(buffer, sel_registerName("commit")) : NULL;
        encoder = buffer ? class_getInstanceMethod(buffer, sel_registerName("renderCommandEncoderWithDescriptor:")) : NULL;
        [queue release];
        [device release];
    }
    if (!types_are(commit, "v16@0:8")) return;
    g_config = ivar_getOffset(cfg);
    g_surfaces = [[NSMapTable strongToWeakObjectsMapTable] retain];
    g_contexts = NSCreateMapTable(NSNonOwnedPointerMapKeyCallBacks, NSIntegerMapValueCallBacks, 0);
    g_drawables = [[NSMapTable strongToWeakObjectsMapTable] retain];
    for (unsigned i = 0; i < sizeof HOOKS / sizeof *HOOKS; i++) {
        *HOOKS[i].orig = method_getImplementation(methods[i]);
        method_setImplementation(methods[i], HOOKS[i].fn);
    }
    o_commit = method_getImplementation(commit);
    method_setImplementation(commit, (IMP)buffer_commit);
    if (types_are(encoder, "@24@0:8@16")) {  /* 认不出画在哪块时退回计数，不影响其余部分 */
        o_encoder = method_getImplementation(encoder);
        method_setImplementation(encoder, (IMP)buffer_encoder);
    }
    /* 只在启用模拟、且编码对得上时才换（之前无条件换，架空了上面的 gating） */
    Class layers = objc_getClass("MTLRenderPassDescriptorInternal");
    Method m = layers ? class_getInstanceMethod(layers, sel_registerName("setRenderTargetArrayLength:")) : NULL;
    if (types_are(m, "v24@0:8Q16")) {
        o_layers = method_getImplementation(m);
        method_setImplementation(m, (IMP)set_layers);
    }
}
