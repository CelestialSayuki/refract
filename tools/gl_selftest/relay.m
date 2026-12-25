/* 不重装系统就试新编的 GL 插件中继：GL_SELFTEST_RELAY=<glvm_relay.c 编出的 dylib>，只影响本进程。
 *
 * 中继平时跑在 MTLCompilerService 里，换它要重装系统卷。这里在本进程里先跑一遍新中继（GL 程序 + pluginData → AIR），把得到的
 * 模块写成位码，再当成一份位码 GL 程序交给渲染器原来的接口。系统里装着的中继对位码只解析、补名字（名字已有就不动），
 * 所以最后编译的就是新中继的结果。新结果和旧的不是同一份输入，也不会命中 Metal 的着色器缓存。
 */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <objc/message.h>
#import <objc/runtime.h>
#include <dlfcn.h>
#include <pthread.h>

void relay_install(void);

#define PLUGIN "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS/libGLVMPlugin.dylib"

static void *(*generate)(void *, const void *, size_t, const void *, size_t, void **, size_t *);
static void *(*new_context)(void);
static void (*free_context)(void *), (*free_module)(void *);
static char *(*module_text)(void *);
static void (*free_text)(char *);
/* libLLVM 的 C 接口里不一定有写位码的，用插件自己写位码的办法（它的 writeByteCode）：C++ 的 WriteBitcodeToFile + raw_svector_ostream */
static void (*write_bitcode)(const void *, void *, int, const void *, int, void *);
static void (*set_unbuffered)(void *), (*end_stream)(void *);
static char *stream_vtable;

static pthread_mutex_t turn = PTHREAD_MUTEX_INITIALIZER;
static const char SOURCE, INPUTS;                             /* 关联对象的键：函数是从哪份 GL 程序建的 */
static id<MTLDevice> gpu;
static __thread int own;                                      /* 正在建替换用的函数，不再套一层 */

struct small_vector { char *data; uint32_t size, capacity; }; /* llvm::SmallVectorImpl<char> */
struct stream {                                               /* llvm::raw_svector_ostream */
    void *vtable;
    char *start, *end, *at;
    uint32_t mode;
    struct small_vector *out;
    char spare[64];
};

/* 首字 0（位码）+ 位码，与渲染器交给编译器的格式相同 */
static NSData *bitcode(void *module)
{
    enum { ROOM = 4 << 20 };
    struct small_vector out = {malloc(ROOM), 4, ROOM};
    struct stream s = {.vtable = stream_vtable + 16, .mode = 1, .out = &out};
    if (!out.data)
        return nil;
    memset(out.data, 0, 4);
    set_unbuffered(&s);
    write_bitcode(module, &s, 0, NULL, 0, NULL);
    end_stream(&s);
    return [NSData dataWithBytesNoCopy:out.data length:out.size freeWhenDone:YES];
}

static NSData *convert(NSData *source, NSData *state)
{
    NSData *result = nil;
    pthread_mutex_lock(&turn);
    void *context = new_context(), *extra = NULL;
    size_t extra_size = 0;
    void *module = generate(context, source.bytes, source.length, state.bytes, state.length, &extra, &extra_size);
    if (module && getenv("GL_SELFTEST_TRACE") && module_text) {
        char *text = module_text(module);
        printf("\n新中继输出的 AIR（pluginData %lu 字节）：\n%s\n", (unsigned long)state.length, text);
        if (free_text)
            free_text(text);
    }
    if (module) {
        result = bitcode(module);
        free_module(module);
    }
    free_context(context);
    pthread_mutex_unlock(&turn);
    return result;
}

/* 函数变体：渲染器拿基础函数加 pluginData 建。先换成新中继的结果再建 */
static void hook_function(id function)
{
    static Class done[4];
    static int count;
    Class cls = object_getClass(function);
    SEL sel = sel_registerName("newFunctionWithPluginData:bitcodeType:");
    Method m = class_getInstanceMethod(cls, sel);
    @synchronized([NSProcessInfo processInfo]) {
        for (int i = 0; i < count; i++)
            if (done[i] == cls)
                return;
        if (!m || count == 4)
            return;
        done[count++] = cls;
        id (*orig)(id, SEL, id, NSUInteger) = (void *)method_getImplementation(m);
        class_replaceMethod(cls, sel, imp_implementationWithBlock(^id (id self, NSData *state, NSUInteger type) {
            NSData *source = objc_getAssociatedObject(self, &SOURCE), *fresh = source ? convert(source, state) : nil;
            id made = nil, result;
            if (fresh) {
                dispatch_data_t data = dispatch_data_create(fresh.bytes, fresh.length, NULL, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
                own++;
                made = ((id (*)(id, SEL, id, id, NSUInteger))objc_msgSend)(gpu, sel_registerName("newFunctionWithGLCoreIR:inputsDescription:functionType:"),
                                                                           data, objc_getAssociatedObject(self, &INPUTS), [self functionType]);
                own--;
                dispatch_release(data);
            }
            if (!made)
                printf("\n    新中继没有用上：%s\n", !source ? "不知道函数来自哪份 GL 程序" : fresh ? "建不出函数" : "中继没有给出模块");
            result = orig(made ?: self, sel, state, type);
            [made release];
            return result;
        }), method_getTypeEncoding(m));
    }
}

static void *need(void *handle, const char *name)
{
    void *symbol = handle ? dlsym(handle, name) : NULL;
    if (!symbol) {
        printf("GL_SELFTEST_RELAY 用不了：%s\n", handle ? name : dlerror());
        exit(2);
    }
    return symbol;
}

/* 要赶在 OpenGL 建着色器之前 */
void relay_install(void)
{
    void *relay = dlopen(getenv("GL_SELFTEST_RELAY"), RTLD_NOW | RTLD_LOCAL);
    generate = need(relay, "oglCodeGenServiceGenerateIRWithPluginDataAndPluginReturnData");
    void (*start)(void) = need(relay, "oglCodeGenServiceInitialize");
    void *plugin = dlopen(PLUGIN, RTLD_NOW | RTLD_LOCAL);     /* 按它找到同一份 libLLVM */
    new_context = need(plugin, "LLVMContextCreate");
    free_context = need(plugin, "LLVMContextDispose");
    free_module = need(plugin, "LLVMDisposeModule");
    module_text = dlsym(plugin, "LLVMPrintModuleToString");
    free_text = dlsym(plugin, "LLVMDisposeMessage");
    write_bitcode = need(plugin, "_ZN4llvm18WriteBitcodeToFileERKNS_6ModuleERNS_11raw_ostreamEbPKNS_18ModuleSummaryIndexEbPNSt3__15arrayIjLm5EEE");
    set_unbuffered = need(plugin, "_ZN4llvm11raw_ostream13SetUnbufferedEv");
    end_stream = need(plugin, "_ZN4llvm11raw_ostreamD2Ev");
    stream_vtable = need(plugin, "_ZTVN4llvm19raw_svector_ostreamE");
    start();

    gpu = MTLCreateSystemDefaultDevice();
    SEL sel = sel_registerName("newFunctionWithGLCoreIR:inputsDescription:functionType:");
    Method m = class_getInstanceMethod(object_getClass(gpu), sel);
    if (!m) {
        puts("GL_SELFTEST_RELAY 用不了：设备没有 newFunctionWithGLCoreIR:");
        exit(2);
    }
    id (*orig)(id, SEL, id, id, NSUInteger) = (void *)method_getImplementation(m);
    class_replaceMethod(object_getClass(gpu), sel, imp_implementationWithBlock(^id (id self, id source, id inputs, NSUInteger type) {
        id function = orig(self, sel, source, inputs, type);
        if (function && !own) {
            const void *bytes;
            size_t size;
            dispatch_data_t flat = dispatch_data_create_map(source, &bytes, &size);
            objc_setAssociatedObject(function, &SOURCE, [NSData dataWithBytes:bytes length:size], OBJC_ASSOCIATION_RETAIN);
            objc_setAssociatedObject(function, &INPUTS, inputs, OBJC_ASSOCIATION_RETAIN);
            dispatch_release(flat);
            hook_function(function);
        }
        return function;
    }), method_getTypeEncoding(m));
}
