// MTLCompiler 把管线编译成插件请求时，直接传进程内的 llvm::Module 指针。13.7 的 Module 由 13 的 libLLVM（3902.67）创建，
// A7 的编译器核心用的是 12.5.8 的 libLLVM（3902.18），LLVMContextImpl 等内部布局不同，混用会写坏 13 的 LLVMContext。
// 这里把 Module 用 13 的 LLVM 写成 bitcode，再用 12 的 LLVM 在它自己的 context 里读回来；其余入口原样转发给核心（re-export）。
// 原 Module 仍归 13 的 context，调用方析构 context 时一并释放。
// 14 的 LLVM 是 10（31001），默认写出的 bitcode 12 读不了；GPUCompiler 自带写 3902 格式的函数，用它（IOS14）。
// 17 的 raw_string_ostream 换了布局，默认不带缓冲、写完字符串就在，析构函数也不再导出（IOS17，另加在 IOS14 上）。
// 17 的写函数也不认 3902 之后才有的 fneg 和 freeze，按两个操作数写会写坏；写出前换成旧写法（lower）。
#include <dlfcn.h>
#include <os/log.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>

#define CORE "/System/Library/PrivateFrameworks/AGXCompilerCo12.framework/AGXCompilerReal"
#define LLVM13 "/usr/lib/libLLVM.dylib"
#define LLVM12 "/usr/lib/libLL12.dylib"

typedef int (*build_fn)(void *compiler, const void *request, uint64_t length, uint64_t options, void *module,
                        void *reply, void *reply_length, void *a7, void **s0, void *s1, void **s2, const char **message);

static build_fn build;
#ifdef IOS14
#define GPUCOMPILER "/System/Library/PrivateFrameworks/GPUCompiler.framework/Libraries/libGPUCompilerImpl.dylib"
// llvm::raw_string_ostream 和 libc++ std::string 的布局，与 14 的 LLVMWriteBitcodeToMemoryBuffer 里现搭的一致
struct string { char *data; size_t size, capacity; };
#ifdef IOS17
struct stream { void **vtable; int kind; char *start, *end, *current; char color; void *tied; int mode; struct string *output; };
#define STREAM(output) {vtable + 2, 0, 0, 0, 0, 0, 0, 0, output}
#else
struct stream { void **vtable; char *start, *end, *current; int mode; struct string *output; };
#define STREAM(output) {vtable + 2, 0, 0, 0, 1, output}
static void (*finish)(struct stream *);
#endif
static void (*write_module)(void *module, struct stream *, int keep_order);
static void **vtable;
#ifdef IOS17
#define WRITER (write_module && vtable && lowering)

#define V void *
#define LLVM_C(X) X(GetFirstFunction, V) X(GetNextFunction, V) X(GetFirstBasicBlock, V) X(GetNextBasicBlock, V) \
    X(GetFirstInstruction, V) X(GetNextInstruction, V) X(GetOperand, V, unsigned) X(TypeOf, V) X(ConstNull, V) X(ConstFNeg, V) \
    X(GetModuleContext, V) X(CreateBuilderInContext, V) X(DisposeBuilder, V) X(PositionBuilderBefore, V, V) \
    X(ReplaceAllUsesWith, V, V) X(InstructionEraseFromParent, V)
#define DECLARE(name, ...) static void *(*name)(__VA_ARGS__);
#define LOAD(name, ...) && (name = dlsym(l13, "LLVM" #name))
LLVM_C(DECLARE)
static int (*opcode)(void *);
static void *(*fsub)(void *builder, void *left, void *right, const char *name);
static void (*copy_fast_math)(void *instruction, const void *from);
static int lowering;

static void lower(void *module) {
    void *builder = CreateBuilderInContext(GetModuleContext(module));
    for (void *f = GetFirstFunction(module); f; f = GetNextFunction(f))
        for (void *b = GetFirstBasicBlock(f); b; b = GetNextBasicBlock(b))
            for (void *i = GetFirstInstruction(b), *next; i; i = next) {
                next = GetNextInstruction(i);
                int kind = opcode(i);
                if (kind != 66 && kind != 68)                                // LLVMFNeg、LLVMFreeze
                    continue;
                void *value = GetOperand(i, 0);
                if (kind == 66) {                                            // -x 就是 -0.0 - x
                    PositionBuilderBefore(builder, i);
                    value = fsub(builder, ConstFNeg(ConstNull(TypeOf(value))), value, "");
                    copy_fast_math(value, i);
                }
                ReplaceAllUsesWith(i, value);
                InstructionEraseFromParent(i);
            }
    DisposeBuilder(builder);
}
#else
#define WRITER (write_module && vtable && finish)
#endif
#else
static void *(*write_module)(void *module);                                  // 13
static const char *(*start13)(void *);
static size_t (*size13)(void *);
static void (*free13)(void *);
#define WRITER (write_module && start13 && size13 && free13)
#endif
static void *(*new_context)(void);                                           // 12
static void (*free_context)(void *);
static void *(*wrap)(const char *data, size_t size, const char *name, int terminated);
static void (*free12)(void *);
static int (*parse)(void *context, void *buffer, void **module, char **message);
static int ready;

static void load(void) {
    void *core = dlopen(CORE, RTLD_NOW), *l13 = dlopen(LLVM13, RTLD_NOW), *l12 = dlopen(LLVM12, RTLD_NOW);
    if (!core || !l13 || !l12) {
        os_log_error(OS_LOG_DEFAULT, "AGXCompilerCo12: dlopen %{public}s", dlerror());
        return;
    }
    build = (build_fn)dlsym(core, "MTLCompilerBuildRequestWithOptions");
#ifdef IOS14
    void *gpu = dlopen(GPUCOMPILER, RTLD_NOW);
    write_module = gpu ? dlsym(gpu, "_ZN4llvm3air22WriteBitcode3902ToFileEPKNS_6ModuleERNS_11raw_ostreamEb") : 0;
    vtable = dlsym(l13, "_ZTVN4llvm18raw_string_ostreamE");
#ifdef IOS17
    opcode = dlsym(l13, "LLVMGetInstructionOpcode");
    fsub = dlsym(l13, "LLVMBuildFSub");
    copy_fast_math = dlsym(l13, "_ZN4llvm11Instruction17copyFastMathFlagsEPKS0_");
    lowering = opcode && fsub && copy_fast_math LLVM_C(LOAD);
#else
    finish = dlsym(l13, "_ZN4llvm18raw_string_ostreamD1Ev");
#endif
#else
    write_module = dlsym(l13, "LLVMWriteBitcodeToMemoryBuffer");
    start13 = dlsym(l13, "LLVMGetBufferStart");
    size13 = dlsym(l13, "LLVMGetBufferSize");
    free13 = dlsym(l13, "LLVMDisposeMemoryBuffer");
#endif
    new_context = dlsym(l12, "LLVMContextCreate");
    free_context = dlsym(l12, "LLVMContextDispose");
    wrap = dlsym(l12, "LLVMCreateMemoryBufferWithMemoryRange");
    free12 = dlsym(l12, "LLVMDisposeMemoryBuffer");
    parse = dlsym(l12, "LLVMParseBitcodeInContext");
    ready = build && WRITER && new_context && free_context && wrap && free12 && parse;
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
#ifdef IOS14
        void *context = new_context(), *copy = 0;
        char *error = 0;
        struct string bitcode = {0};
        struct stream stream = STREAM(&bitcode);
#ifdef IOS17
        lower(module);
#endif
        write_module(module, &stream, 0);
#ifndef IOS17
        finish(&stream);                                                     // 析构时把缓冲区写进字符串
#endif
        void *buffer = wrap(bitcode.data, bitcode.size, "air", 0);
#else
        void *bitcode = write_module(module), *context = new_context(), *copy = 0;
        char *error = 0;
        void *buffer = wrap(start13(bitcode), size13(bitcode), "air", 0);
#endif
        int failed = parse(context, buffer, &copy, &error);
        free12(buffer);
#ifdef IOS14
        free(bitcode.data);                                                  // bitcode 远长于短字符串上限，data 总是堆指针
#else
        free13(bitcode);
#endif
        int result = 1;
        if (!failed)
            result = build(compiler, request, length, options, copy, reply, reply_length, a7, s0, s1, s2, message);
        free_context(context);                                               // 核心没释放的 Module 也在这里释放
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
