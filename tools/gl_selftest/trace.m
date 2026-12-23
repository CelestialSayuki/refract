/* gl_selftest --trace：打印 OpenGL 渲染器（AppleMetalOpenGLRenderer）发给 Metal 的调用，查 GPU 画错时用。
 *
 * 渲染器取到队列、命令缓冲、编码器后会缓存方法实现，所以每拿到一个新对象就先给它的类换上带打印的实现，再交回去。
 * 只包一层：打印后原样调用原实现。绑定的缓冲、管线反射里的参数名对不上，就是 glvm_relay.c 的命名问题；
 * 命令缓冲带错误，就是 GPU 执行时出的问题。
 *
 * 环境变量 GL_SELFTEST_TRY 在本进程里试改法，不用重装系统就能知道有没有用（逗号分隔）：
 *   ubo 给没有名字的缓冲参数补上 vs_/fs_ubo_N；ms_usage 多重采样纹理加上着色器读和视图用途；ms_shared 多重采样纹理
 *   放共享内存；ms_noview 不建多重采样纹理的视图，直接用原纹理；ms_store 多重采样附件开头就定下存储动作。
 * GL_SELFTEST_SHIM=<dylib>：先加载一份新编的 agx_shim.c（叠在系统里那份之上），重装前先试。
 *
 * 也能单独编成动态库查别的程序（trace_app.sh 把它加进程序副本的加载命令）：编译时给 TRACE_OUT（输出文件）和
 * TRACE_SHIM（agx_shim 的路径），加载时自动装好并让这个进程走 GPU，另外记下着色器源码和绑到纹理的 IOSurface。
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>
#import <IOSurface/IOSurface.h>
#include <dlfcn.h>
#include <pthread.h>
#include <sys/time.h>

void trace_install(void);

static void line(const char *format, ...) __attribute__((format(printf, 1, 2)));
static void line(const char *format, ...)
{
    char text[1024];
    va_list args;
    va_start(args, format);
    vsnprintf(text, sizeof text, format, args);
    va_end(args);
#ifdef TRACE_OUT
    static FILE *out;
    static int lines;
    static dispatch_once_t once;
    struct timeval now;
    uint64_t thread;
    dispatch_once(&once, ^{ out = fopen(TRACE_OUT, "w"); });
    if (!out || __sync_fetch_and_add(&lines, 1) > 100000)    /* 一直画着的程序不能写满磁盘 */
        return;
    gettimeofday(&now, NULL);
    pthread_threadid_np(NULL, &thread);
    fprintf(out, "%ld.%03d %llx %s\n", now.tv_sec % 100000, (int)now.tv_usec / 1000, thread, text);
    fflush(out);
#else
    printf("\n    %s", text);
    fflush(stdout);
#endif
}

/* 纹理的大小、格式和来源（IOSurface 的平面、行距） */
static const char *about(id<MTLTexture> t)
{
    static __thread char text[4][400];
    static __thread unsigned next;
    char *s = text[next++ % 4];
    if (!t)
        return "空";
    int n = snprintf(s, sizeof text[0], "%p %lux%lux%lu 类型 %lu 格式 %lu 层 %lu 级 %lu 采样数 %lu 存储模式 %lu 用途 %lu", (void *)t, (unsigned long)t.width,
                     (unsigned long)t.height, (unsigned long)t.depth, (unsigned long)t.textureType, (unsigned long)t.pixelFormat,
                     (unsigned long)t.arrayLength, (unsigned long)t.mipmapLevelCount, (unsigned long)t.sampleCount,
                     (unsigned long)t.storageMode, (unsigned long)t.usage);
    IOSurfaceRef f = t.iosurface;
    size_t plane = t.iosurfacePlane;
    if (f)
        n += snprintf(s + n, sizeof text[0] - n, "，IOSurface %u 格式 %08x %zux%zu 平面 %zu/%zu 行距 %zu 偏移 %zu 总长 %zu", IOSurfaceGetID(f),
                      IOSurfaceGetPixelFormat(f), IOSurfaceGetWidth(f), IOSurfaceGetHeight(f), plane, IOSurfaceGetPlaneCount(f),
                      IOSurfaceGetBytesPerRowOfPlane(f, plane),
                      (size_t)((char *)IOSurfaceGetBaseAddressOfPlane(f, plane) - (char *)IOSurfaceGetBaseAddress(f)), IOSurfaceGetAllocSize(f));
    if (t.buffer)
        snprintf(s + n, sizeof text[0] - n, "，缓冲 %p 偏移 %lu 行距 %lu", (void *)t.buffer, (unsigned long)t.bufferOffset, (unsigned long)t.bufferBytesPerRow);
    return s;
}

static BOOL first_time(id object, const char *role)          /* 每个类每种角色只换一次 */
{
    static NSMutableSet *seen;
    NSString *key = [NSString stringWithFormat:@"%s %s", role, object_getClassName(object)];
    @synchronized([NSProcessInfo processInfo]) {
        if (!seen)
            seen = [NSMutableSet new];
        if (!object || [seen containsObject:key])
            return NO;
        [seen addObject:key];
    }
    line("%s 的类：%s", role, object_getClassName(object));
    return YES;
}

/* 把 object 所属类的 name 换成：先执行 BEFORE，再调原实现。类没有这个方法就跳过 */
#define UNWRAP(...) __VA_ARGS__
#define HOOK(object, name, PARAMS, ARGS, BEFORE) do { \
        SEL sel_ = sel_registerName(name); \
        Method m_ = class_getInstanceMethod(object_getClass(object), sel_); \
        if (!m_) break; \
        void (*orig_)(id, SEL UNWRAP PARAMS) = (void *)method_getImplementation(m_); \
        class_replaceMethod(object_getClass(object), sel_, imp_implementationWithBlock(^void (id self UNWRAP PARAMS) { \
            BEFORE; \
            orig_(self, sel_ UNWRAP ARGS); \
        }), method_getTypeEncoding(m_)); \
    } while (0)
/* 同上，但方法返回对象 r：先执行 BEFORE，调完原实现再执行 AFTER */
#define HOOK_RESULT(object, name, PARAMS, ARGS, AFTER) HOOK_AROUND(object, name, PARAMS, ARGS, (void)0, AFTER)
#define HOOK_AROUND(object, name, PARAMS, ARGS, BEFORE, AFTER) do { \
        SEL sel_ = sel_registerName(name); \
        Method m_ = class_getInstanceMethod(object_getClass(object), sel_); \
        if (!m_) break; \
        id (*orig_)(id, SEL UNWRAP PARAMS) = (void *)method_getImplementation(m_); \
        class_replaceMethod(object_getClass(object), sel_, imp_implementationWithBlock(^id (id self UNWRAP PARAMS) { \
            BEFORE; \
            id r = orig_(self, sel_ UNWRAP ARGS); \
            AFTER; \
            return r; \
        }), method_getTypeEncoding(m_)); \
    } while (0)

static BOOL try(const char *name)
{
    const char *list = getenv("GL_SELFTEST_TRY");
    return list && [[@(list) componentsSeparatedByString:@","] containsObject:@(name)];
}

static const char STAGE;                                     /* 关联对象的键：参数属于哪个阶段 */

static void name_blocks(NSArray *arguments, NSString *stage, NSUInteger base)
{
    for (MTLArgument *a in arguments) {
        if (a.type != MTLArgumentTypeBuffer || a.name.length || a.index < base)
            continue;
        objc_setAssociatedObject(a, &STAGE, [NSString stringWithFormat:@"%@_ubo_%lu", stage, (unsigned long)(a.index - base)],
                                 OBJC_ASSOCIATION_RETAIN);
        if (first_time(a, "参数"))
            HOOK_RESULT(a, "name", (), (), r = objc_getAssociatedObject(self, &STAGE) ?: r);
    }
}

static void describe(const char *stage, NSArray *arguments)
{
    for (MTLArgument *a in arguments)
        line("  %s 参数 %-20s %s %lu%s", stage, a.name.UTF8String,
             a.type == MTLArgumentTypeBuffer ? "缓冲" : a.type == MTLArgumentTypeTexture ? "纹理" : a.type == MTLArgumentTypeSampler ? "采样器" : "其他",
             (unsigned long)a.index, a.active ? "" : "（未用）");
}

static void hook_render(id e)
{
    if (!first_time(e, "渲染编码器"))
        return;
    HOOK(e, "setRenderPipelineState:", (, id p), (, p), line("setRenderPipelineState %p", (void *)p));
    HOOK(e, "setVertexBuffer:offset:atIndex:", (, id b, NSUInteger o, NSUInteger i), (, b, o, i),
         line("setVertexBuffer %lu：%p 长 %lu 偏移 %lu", (unsigned long)i, (void *)b, (unsigned long)[b length], (unsigned long)o));
    HOOK(e, "setFragmentBuffer:offset:atIndex:", (, id b, NSUInteger o, NSUInteger i), (, b, o, i),
         line("setFragmentBuffer %lu：%p 长 %lu 偏移 %lu", (unsigned long)i, (void *)b, (unsigned long)[b length], (unsigned long)o));
    HOOK(e, "setVertexBufferOffset:atIndex:", (, NSUInteger o, NSUInteger i), (, o, i),
         line("setVertexBufferOffset %lu：%lu", (unsigned long)i, (unsigned long)o));
    HOOK(e, "setFragmentBufferOffset:atIndex:", (, NSUInteger o, NSUInteger i), (, o, i),
         line("setFragmentBufferOffset %lu：%lu", (unsigned long)i, (unsigned long)o));
    HOOK(e, "setVertexBytes:length:atIndex:", (, const void *p, NSUInteger n, NSUInteger i), (, p, n, i),
         line("setVertexBytes %lu：长 %lu", (unsigned long)i, (unsigned long)n));
    HOOK(e, "setFragmentBytes:length:atIndex:", (, const void *p, NSUInteger n, NSUInteger i), (, p, n, i),
         line("setFragmentBytes %lu：长 %lu", (unsigned long)i, (unsigned long)n));
    HOOK(e, "setFragmentTexture:atIndex:", (, id t, NSUInteger i), (, t, i),
         line("setFragmentTexture %lu：%s", (unsigned long)i, about(t)));
    HOOK(e, "setVertexTexture:atIndex:", (, id t, NSUInteger i), (, t, i),
         line("setVertexTexture %lu：%s", (unsigned long)i, about(t)));
    HOOK(e, "setFragmentSamplerState:atIndex:", (, id m, NSUInteger i), (, m, i),
         line("setFragmentSamplerState %lu：%p", (unsigned long)i, (void *)m));
    HOOK(e, "setViewport:", (, MTLViewport v), (, v),
         line("setViewport %g,%g %gx%g 深度 %g–%g", v.originX, v.originY, v.width, v.height, v.znear, v.zfar));
    HOOK(e, "setScissorRect:", (, MTLScissorRect v), (, v),
         line("setScissorRect %lu,%lu %lux%lu", (unsigned long)v.x, (unsigned long)v.y, (unsigned long)v.width, (unsigned long)v.height));
    if (!try("ms_store"))                                    /* 开头已定下动作时不能再改 */
        HOOK(e, "setColorStoreAction:atIndex:", (, NSUInteger a, NSUInteger i), (, a, i),
             line("setColorStoreAction %lu：%lu", (unsigned long)i, (unsigned long)a));
    HOOK(e, "setColorResolveTexture:slice:depthPlane:level:atIndex:",
         (, id t, NSUInteger s, NSUInteger d, NSUInteger l, NSUInteger i), (, t, s, d, l, i),
         line("setColorResolveTexture %lu：%p", (unsigned long)i, (void *)t));
    HOOK(e, "setColorResolveTexture:slice:depthPlane:level:yInvert:atIndex:",
         (, id t, NSUInteger s, NSUInteger d, NSUInteger l, BOOL y, NSUInteger i), (, t, s, d, l, y, i),
         line("setColorResolveTexture %lu：%p yInvert %d", (unsigned long)i, (void *)t, y));
    HOOK(e, "drawPrimitives:vertexStart:vertexCount:", (, NSUInteger t, NSUInteger s, NSUInteger n), (, t, s, n),
         line("drawPrimitives 类型 %lu 起 %lu 数 %lu", (unsigned long)t, (unsigned long)s, (unsigned long)n));
    HOOK(e, "drawPrimitives:vertexStart:vertexCount:instanceCount:baseInstance:",
         (, NSUInteger t, NSUInteger s, NSUInteger n, NSUInteger c, NSUInteger b), (, t, s, n, c, b),
         line("drawPrimitives 类型 %lu 起 %lu 数 %lu 实例 %lu 起始实例 %lu", (unsigned long)t, (unsigned long)s, (unsigned long)n, (unsigned long)c, (unsigned long)b));
    HOOK(e, "drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:baseVertex:baseInstance:",
         (, NSUInteger t, NSUInteger n, NSUInteger k, id b, NSUInteger o, NSUInteger c, NSInteger v, NSUInteger i), (, t, n, k, b, o, c, v, i),
         line("drawIndexedPrimitives 类型 %lu 数 %lu 实例 %lu 起始顶点 %ld 起始实例 %lu", (unsigned long)t, (unsigned long)n, (unsigned long)c, (long)v, (unsigned long)i));
    HOOK(e, "endEncoding", (), (), line("渲染 endEncoding"));
}

#define SIZE(v) (unsigned long)(v).width, (unsigned long)(v).height, (unsigned long)(v).depth
#define AT(v) (unsigned long)(v).x, (unsigned long)(v).y, (unsigned long)(v).z

static void hook_compute(id e)
{
    if (!first_time(e, "计算编码器"))
        return;
    HOOK(e, "setComputePipelineState:", (, id p), (, p),
         line("setComputePipelineState %p %s", (void *)p, [[p label] UTF8String] ?: ""));
    HOOK(e, "setTexture:atIndex:", (, id t, NSUInteger i), (, t, i), line("计算 setTexture %lu：%s", (unsigned long)i, about(t)));
    HOOK(e, "setBuffer:offset:atIndex:", (, id b, NSUInteger o, NSUInteger i), (, b, o, i),
         line("计算 setBuffer %lu：%p 长 %lu 偏移 %lu", (unsigned long)i, (void *)b, (unsigned long)[b length], (unsigned long)o));
    HOOK(e, "setBytes:length:atIndex:", (, const void *p, NSUInteger n, NSUInteger i), (, p, n, i),
         line("计算 setBytes %lu：长 %lu", (unsigned long)i, (unsigned long)n));
    HOOK(e, "dispatchThreads:threadsPerThreadgroup:", (, MTLSize n, MTLSize g), (, n, g),
         line("dispatchThreads %lux%lux%lu 每组 %lux%lux%lu", SIZE(n), SIZE(g)));
    HOOK(e, "dispatchThreadgroups:threadsPerThreadgroup:", (, MTLSize n, MTLSize g), (, n, g),
         line("dispatchThreadgroups %lux%lux%lu 每组 %lux%lux%lu", SIZE(n), SIZE(g)));
    HOOK(e, "endEncoding", (), (), line("计算 endEncoding"));
}

static void hook_blit(id e)
{
    if (!first_time(e, "blit 编码器"))
        return;
    HOOK(e, "copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:",
         (, id a, NSUInteger as, NSUInteger al, MTLOrigin ao, MTLSize z, id b, NSUInteger bs, NSUInteger bl, MTLOrigin bo), (, a, as, al, ao, z, b, bs, bl, bo),
         line("blit 纹理→纹理 %lux%lux%lu：%s @%lu,%lu,%lu → %s @%lu,%lu,%lu", SIZE(z), about(a), AT(ao), about(b), AT(bo)));
    HOOK(e, "copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:",
         (, id a, NSUInteger o, NSUInteger w, NSUInteger h, MTLSize z, id b, NSUInteger bs, NSUInteger bl, MTLOrigin bo), (, a, o, w, h, z, b, bs, bl, bo),
         line("blit 缓冲→纹理 %lux%lux%lu：%p 长 %lu 偏移 %lu 行距 %lu → %s @%lu,%lu,%lu", SIZE(z), (void *)a, (unsigned long)[a length], (unsigned long)o, (unsigned long)w, about(b), AT(bo)));
    HOOK(e, "copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:destinationBytesPerRow:destinationBytesPerImage:",
         (, id a, NSUInteger as, NSUInteger al, MTLOrigin ao, MTLSize z, id b, NSUInteger o, NSUInteger w, NSUInteger h), (, a, as, al, ao, z, b, o, w, h),
         line("blit 纹理→缓冲 %lux%lux%lu：%s @%lu,%lu,%lu → %p 长 %lu 偏移 %lu 行距 %lu", SIZE(z), about(a), AT(ao), (void *)b, (unsigned long)[b length], (unsigned long)o, (unsigned long)w));
    HOOK(e, "copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:",
         (, id a, NSUInteger o, id b, NSUInteger p, NSUInteger n), (, a, o, b, p, n),
         line("blit 缓冲→缓冲 %p+%lu → %p+%lu 长 %lu", (void *)a, (unsigned long)o, (void *)b, (unsigned long)p, (unsigned long)n));
    HOOK(e, "generateMipmapsForTexture:", (, id t), (, t), line("blit 生成 mipmap：%s", about(t)));
    HOOK(e, "endEncoding", (), (), line("blit endEncoding"));
}

static void pass(id b, MTLRenderPassDescriptor *d)
{
    line("渲染编码（命令缓冲 %p）", (void *)b);
    for (NSUInteger i = 0; i < 8; i++) {
        MTLRenderPassColorAttachmentDescriptor *c = d.colorAttachments[i];
        if (c.texture.sampleCount > 1 && c.storeAction == MTLStoreActionUnknown && try("ms_store"))
            c.storeAction = MTLStoreActionStore;
        if (c.texture)
            line("渲染开始：颜色 %lu 纹理 %s，load %lu store %lu，解析到 %s", (unsigned long)i, about(c.texture),
                 (unsigned long)c.loadAction, (unsigned long)c.storeAction, about(c.resolveTexture));
    }
    if (d.depthAttachment.texture)
        line("渲染开始：深度 %s，load %lu store %lu", about(d.depthAttachment.texture), (unsigned long)d.depthAttachment.loadAction,
             (unsigned long)d.depthAttachment.storeAction);
}

static void watch(id<MTLCommandBuffer> b)
{
    line("提交命令缓冲 %p", (void *)b);
    [b addCompletedHandler:^(id<MTLCommandBuffer> done) {
        line("命令缓冲 %p 完成：状态 %lu%s%s", (void *)done, (unsigned long)done.status, done.error ? "，错误 " : "",
             done.error ? done.error.description.UTF8String : "");
    }];
}

static void hook_buffer(id b)
{
    if (!first_time(b, "命令缓冲"))
        return;
    HOOK_AROUND(b, "renderCommandEncoderWithDescriptor:", (, id d), (, d), pass(self, d), hook_render(r));
    HOOK_RESULT(b, "blitCommandEncoder", (), (), line("blit 编码（命令缓冲 %p）", (void *)self); hook_blit(r));
    HOOK_RESULT(b, "computeCommandEncoder", (), (), line("计算编码（命令缓冲 %p）", (void *)self); hook_compute(r));
    HOOK_RESULT(b, "computeCommandEncoderWithDispatchType:", (, NSUInteger t), (, t), line("计算编码（命令缓冲 %p）", (void *)self); hook_compute(r));
    HOOK(b, "commit", (), (), watch(self));
    HOOK(b, "commitAndHold", (), (), line("commitAndHold %p", (void *)self));
}

static void hook_queue(id q)
{
    if (!first_time(q, "命令队列"))
        return;
    HOOK_RESULT(q, "commandBuffer", (), (), hook_buffer(r));
    HOOK_RESULT(q, "commandBufferWithUnretainedReferences", (), (), hook_buffer(r));
}

static void hook_texture(id t)
{
    if ([(id<MTLTexture>)t sampleCount] < 2)
        return;
    line("多重采样纹理 %p：用途 %lu 存储模式 %lu 采样数 %lu", (void *)t, (unsigned long)[(id<MTLTexture>)t usage],
         (unsigned long)[(id<MTLTexture>)t storageMode], (unsigned long)[(id<MTLTexture>)t sampleCount]);
    if (!first_time(t, "纹理"))
        return;
    SEL plain = sel_registerName("newTextureViewWithPixelFormat:textureType:levels:slices:");
    SEL swizzled = sel_registerName("newTextureViewWithPixelFormat:textureType:levels:slices:swizzle:");
    for (int i = 0; i < 2; i++) {
        SEL sel = i ? swizzled : plain;
        Method m = class_getInstanceMethod(object_getClass(t), sel);
        if (!m)
            continue;
        id (*orig)(id, SEL, NSUInteger, NSUInteger, NSRange, NSRange, uint32_t) = (void *)method_getImplementation(m);
        class_replaceMethod(object_getClass(t), sel, imp_implementationWithBlock(
            ^id (id self, NSUInteger format, NSUInteger type, NSRange levels, NSRange slices, uint32_t swizzle) {
                BOOL skip = [(id<MTLTexture>)self sampleCount] > 1 && try("ms_noview");
                id r = skip ? [self retain] : orig(self, sel, format, type, levels, slices, swizzle);
                if ([(id<MTLTexture>)self sampleCount] > 1)
                    line("视图 %p：来自 %p 格式 %lu 类型 %lu%s", (void *)r, (void *)self, (unsigned long)format, (unsigned long)type, skip ? "（没建，用原纹理）" : "");
                return r;
            }), method_getTypeEncoding(m));
    }
}

static void adjust(MTLTextureDescriptor *d)
{
    if (d.sampleCount < 2)
        return;
    if (try("ms_usage"))
        d.usage |= MTLTextureUsageShaderRead | MTLTextureUsagePixelFormatView;
    if (try("ms_shared"))
        d.storageMode = MTLStorageModeShared;
}

void trace_install(void)
{
    id device = MTLCreateSystemDefaultDevice();
#ifdef TRACE_SHIM
    const char *shim = TRACE_SHIM;
#else
    const char *shim = getenv("GL_SELFTEST_SHIM");
#endif
    if (!first_time(device, "设备"))
        return;
    if (shim)                                                /* 构造函数要在驱动的类登记之后跑 */
        line("加载 %s：%s", shim, dlopen(shim, RTLD_NOW) ? "好" : dlerror());
    HOOK_AROUND(device, "newTextureWithDescriptor:", (, id d), (, d), adjust(d), hook_texture(r));
    HOOK_RESULT(device, "newTextureWithDescriptor:iosurface:plane:", (, id d, IOSurfaceRef f, NSUInteger p), (, d, f, p),
                line("IOSurface 纹理 %s", about(r)));
    HOOK_RESULT(device, "newCommandQueue", (), (), hook_queue(r));
    HOOK_RESULT(device, "newCommandQueueWithDescriptor:", (, id d), (, d), hook_queue(r));
    HOOK_RESULT(device, "newRenderPipelineStateWithDescriptor:options:reflection:error:",
                (, MTLRenderPipelineDescriptor *d, NSUInteger o, MTLRenderPipelineReflection **f, NSError **e), (, d, o, f, e),
                line("建管线 %p：顶点 %s 片元 %s 采样数 %lu 颜色格式 %lu%s%s", (void *)r, d.vertexFunction.name.UTF8String,
                     d.fragmentFunction.name.UTF8String, (unsigned long)d.rasterSampleCount, (unsigned long)d.colorAttachments[0].pixelFormat,
                     r ? "" : "，失败：", r || !e ? "" : (*e).description.UTF8String);
                if (r && f && *f && try("ubo")) { name_blocks((*f).vertexArguments, @"vs", 18); name_blocks((*f).fragmentArguments, @"fs", 2); }
                if (r && f && *f) { describe("顶点", (*f).vertexArguments); describe("片元", (*f).fragmentArguments); });
}

#ifdef TRACE_OUT
#include <OpenGL/OpenGL.h>
#include <OpenGL/gl.h>
#include <OpenGL/glext.h>
#include <OpenGL/CGLIOSurface.h>

#define INTERPOSE(mine, theirs) \
    __attribute__((used, section("__DATA,__interpose"))) static const struct { const void *a, *b; } mine##_entry = {(const void *)mine, (const void *)theirs}

/* 长文本拆行打印 */
static void source(const char *what, const char *text, long length)
{
    line("%s，长 %ld：", what, length);
    for (const char *end = text + length; text < end;) {
        const char *stop = memchr(text, '\n', (size_t)(end - text)) ?: end;
        line("  | %.*s", (int)(stop - text), text);
        text = stop + 1;
    }
}

static void shader_source(GLuint shader, GLsizei count, const GLchar *const *text, const GLint *length)
{
    for (GLsizei i = 0; i < count; i++)
        source("glShaderSource", text[i], length && length[i] >= 0 ? length[i] : (long)strlen(text[i]));
    glShaderSource(shader, count, text, length);
}
INTERPOSE(shader_source, glShaderSource);

static void program_string(GLenum target, GLenum format, GLsizei length, const GLvoid *text)
{
    source(target == GL_VERTEX_PROGRAM_ARB ? "ARB 顶点程序" : "ARB 片元程序", text, length);
    glProgramStringARB(target, format, length, text);
}
INTERPOSE(program_string, glProgramStringARB);

static CGLError bind_surface(CGLContextObj c, GLenum target, GLenum inside, GLsizei w, GLsizei h, GLenum format, GLenum type, IOSurfaceRef f, GLuint plane)
{
    CGLError e = CGLTexImageIOSurface2D(c, target, inside, w, h, format, type, f, plane);
    line("CGLTexImageIOSurface2D %x 内部格式 %x %dx%d %x/%x IOSurface %u 格式 %08x 平面 %u 行距 %zu → %d", target, inside, w, h, format, type,
         f ? IOSurfaceGetID(f) : 0, f ? IOSurfaceGetPixelFormat(f) : 0, plane, f ? IOSurfaceGetBytesPerRowOfPlane(f, plane) : 0, e);
    return e;
}
INTERPOSE(bind_surface, CGLTexImageIOSurface2D);

__attribute__((constructor)) static void trace_app(void)
{
    setenv("REFRACT_GL", "gpu", 1);
    line("跟踪库已加载：%s", getprogname());
    @autoreleasepool { trace_install(); }
}
#endif
