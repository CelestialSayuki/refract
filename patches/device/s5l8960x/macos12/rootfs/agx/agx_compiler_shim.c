// macOS 12 A7 着色器编译器转接层：iPadOS 15 的 MTLCompiler（LLVM 31001，放在 GPUCompiler.framework/iOS/）
// 经 libGPUCompilerImpl::WriteBitcode3902ToFile 转成 3902 bitcode，再交给 12.5.8 的 libLL12 + AGXCompilerReal。
#include <dlfcn.h>
#include <os/log.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>

#define CORE "/System/Library/PrivateFrameworks/AGXCompilerCo12.framework/AGXCompilerReal"
#define LLVM15 "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS/libLLVM.dylib"
#define GPUCOMPILER "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS/libGPUCompilerImpl.dylib"
#define LLVM12 "/usr/lib/libLL12.dylib"

typedef int (*build_fn)(void *compiler, const void *request, uint64_t length, uint64_t options, void *module,
                        void *reply, void *reply_length, void *a7, void **s0, void *s1, void **s2, const char **message);

struct string { char *data; size_t size, capacity; };
struct stream { void **vtable; char *start, *end, *current; int mode; struct string *output; };

static build_fn build;
static void (*write_module)(void *module, struct stream *, int keep_order);
static void **vtable;
static void (*finish)(struct stream *);
static void *(*new_context)(void);
static void (*free_context)(void *);
static void *(*wrap)(const char *data, size_t size, const char *name, int terminated);
static void (*free12)(void *);
static int (*parse)(void *context, void *buffer, void **module, char **message);
static int ready;

static void load(void) {
    void *core = dlopen(CORE, RTLD_NOW), *l15 = dlopen(LLVM15, RTLD_NOW),
         *gpu = dlopen(GPUCOMPILER, RTLD_NOW), *l12 = dlopen(LLVM12, RTLD_NOW);
    if (!core || !l15 || !gpu || !l12) {
        os_log_error(OS_LOG_DEFAULT, "AGXCompilerCo12: dlopen %{public}s", dlerror());
        return;
    }
    build = (build_fn)dlsym(core, "MTLCompilerBuildRequestWithOptions");
    write_module = dlsym(gpu, "_ZN4llvm3air22WriteBitcode3902ToFileEPKNS_6ModuleERNS_11raw_ostreamEb");
    vtable = dlsym(l15, "_ZTVN4llvm18raw_string_ostreamE");
    finish = dlsym(l15, "_ZN4llvm18raw_string_ostreamD1Ev");
    new_context = dlsym(l12, "LLVMContextCreate");
    free_context = dlsym(l12, "LLVMContextDispose");
    wrap = dlsym(l12, "LLVMCreateMemoryBufferWithMemoryRange");
    free12 = dlsym(l12, "LLVMDisposeMemoryBuffer");
    parse = dlsym(l12, "LLVMParseBitcodeInContext");
    ready = build && write_module && vtable && finish && new_context && free_context && wrap && free12 && parse;
}

__attribute__((visibility("default")))
int MTLCompilerBuildRequestWithOptions(void *compiler, const void *request, uint64_t length, uint64_t options, void *module,
                                       void *reply, void *reply_length, void *a7, void **s0, void *s1, void **s2,
                                       const char **message) {
    static pthread_once_t once = PTHREAD_ONCE_INIT;
    pthread_once(&once, load);
    const char *why = "A7 compiler shim: cannot load compiler core";
    if (ready && !module)
        return build(compiler, request, length, options, 0, reply, reply_length, a7, s0, s1, s2, message);
    if (ready) {
        void *context = new_context(), *copy = 0;
        char *error = 0;
        struct string bitcode = {0};
        struct stream stream = {vtable + 2, 0, 0, 0, 1, &bitcode};
        write_module(module, &stream, 0);
        finish(&stream);
        void *buffer = wrap(bitcode.data, bitcode.size, "air", 0);
        int failed = parse(context, buffer, &copy, &error);
        free12(buffer);
        free(bitcode.data);
        int result = 1;
        if (!failed)
            result = build(compiler, request, length, options, copy, reply, reply_length, a7, s0, s1, s2, message);
        free_context(context);
        if (!failed)
            return result;
        os_log_error(OS_LOG_DEFAULT, "AGXCompilerCo12: bitcode %{public}s", error ? error : "?");
        why = "A7 compiler shim: cannot read AIR module";
    }
    *s0 = 0;
    *s2 = 0;
    *message = why;
    return 1;
}
