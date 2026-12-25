/* OpenGL 走 GPU：iPadOS 的 MTLCompiler 按 iOS 路径 /System/Library/Frameworks/OpenGLES.framework/libGLVMPlugin.dylib 加载
 * GL 着色器插件（把 GL 程序转成 AIR）。本库放在这个路径上，加载真正的插件，并做四件事：
 *
 * 1. 按输入的首字选插件（两个插件的分派表相同，都链 iPadOS 的 libLLVM，ipados.py 放进 GPUCompiler.framework/iOS）：
 *    - LLVM 位码（0，或直接是包装头 0x0B17C0DE）：插件只解析，用 iPadOS 的 libGLVMPlugin；
 *    - 其余（1 固定管线顶点、2 固定管线片元、3 GLSL、4 ARB 程序）：IR 由插件生成，用 macOS 自带的桌面版
 *      libGLVMPlugin31001。iOS 版是给 GLES 的，不能代替：uniform 缓冲放在 12 号（桌面版 0 号；渲染器把顶点缓冲绑在
 *      2–17 号，12 会撞上），状态参数的编号也不同（iOS 版多了矩阵调色板），片元颜色用 half。
 *      桌面版加载失败时返回空模块（编译失败），不退回 iOS 版：绑定错的着色器会读未绑定的缓冲。
 * 2. 补 oglCodeGenServiceGenerateIRWithPluginData / …AndPluginReturnData：macOS 的 OpenGL（AppleMetalOpenGLRenderer）是桌面 GL，
 *    MTLCompiler 对桌面 GL 不检查就调这两个，两个插件都没有。pluginData 是函数变体的状态，插件没有接收它的入口，
 *    先走 GenerateIR，再由 glvm_state.h 按它改写 IR：alpha test 与用户裁剪面。其余状态（GLSL 的 flat shading、双面颜色、
 *    点大小等）仍然丢掉；改不了的打一行日志（子系统 com.refract.gl），照旧用没改过的模块。
 * 3. 入口函数：插件命名为 "#main"，macOS 的 OpenGL 按 "__main" 找。
 * 4. 参数名：AppleMetalOpenGLRenderer 按反射里的名字决定绑定什么——下标 0 的 uniform 缓冲叫 vs_/fs_uniform_buffer，纹理
 *    vs_/fs_tex_N，采样器 vs_/fs_smp_N（与 Apple Silicon 上实测的反射一致），GLSL（3 或位码）的 uniform block 叫
 *    vs_/fs_ubo_N（第 N 个放在顶点 18+N、片元 2+N，A8X 上实测的反射如此）。插件不给名字，渲染器就不送 uniform，
 *    GPU 读未绑定的缓冲，命令缓冲报 Invalid Resource。变换反馈的 tf_buffer_N 还没有命名。
 * 3、4 用 LLVM C API 打印模块、改文本、在同一 LLVMContext 里重新解析（iPadOS libLLVM 没导出改 MDNode 操作数的 C 接口）；
 * 解析失败就打日志、返回空模块（编译失败）：没改名的模块渲染器找不到入口、也不会绑定缓冲，不能交给 GPU。
 */
#include <dlfcn.h>
#include <os/log.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PLUGIN "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS/libGLVMPlugin.dylib"
#define DESKTOP_PLUGIN "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS/libGLVMPlugin-desktop.dylib"

enum { GLSL = 3 };                                       /* 输入首字：GLSL 程序 */
enum { UBO_VERTEX = 18, UBO_FRAGMENT = 2 };              /* uniform block 0 的缓冲号 */

typedef void *(*generate_fn)(void *, const void *, size_t);
static void *plugin;
static void (*plugin_init)(void);
static void (*plugin_term)(void);
static generate_fn plugin_generate;
static void (*desktop_init)(void);
static void (*desktop_term)(void);
static generate_fn desktop_generate;
static char *(*print_module)(void *);
static void (*dispose_message)(char *);
static void *(*memory_buffer)(const char *, size_t, const char *);
static int (*parse_ir)(void *, void *, void **, char **);
static void (*dispose_module)(void *);

static os_log_t relay_log(void)
{
    static os_log_t log;
    if (!log)
        log = os_log_create("com.refract.gl", "glvm");       /* 同名返回同一对象，重复建无害 */
    return log;
}

static void load_once(void)
{
    void *handle = dlopen(PLUGIN, RTLD_NOW | RTLD_LOCAL);
    void *desktop;
    if (!handle) {
        os_log_error(relay_log(), "GL 插件加载失败：%{public}s", dlerror());
        return;
    }
    desktop = dlopen(DESKTOP_PLUGIN, RTLD_NOW | RTLD_LOCAL);
    if (desktop) {
        desktop_init = dlsym(desktop, "oglCodeGenServiceInitialize");
        desktop_term = dlsym(desktop, "oglCodeGenServiceTerminate");
        desktop_generate = (generate_fn)dlsym(desktop, "oglCodeGenServiceGenerateIR");
    } else {
        os_log_error(relay_log(), "桌面 GL 插件加载失败，固定管线与 ARB 程序不可用：%{public}s", dlerror());
    }
    plugin_init = dlsym(handle, "oglCodeGenServiceInitialize");
    plugin_term = dlsym(handle, "oglCodeGenServiceTerminate");
    plugin_generate = (generate_fn)dlsym(handle, "oglCodeGenServiceGenerateIR");
    /* 用插件自己依赖的那份 libLLVM（按句柄查，只在插件及其依赖里找；进程里可能还有别的 libLLVM） */
    print_module = dlsym(handle, "LLVMPrintModuleToString");
    dispose_message = dlsym(handle, "LLVMDisposeMessage");
    memory_buffer = dlsym(handle, "LLVMCreateMemoryBufferWithMemoryRangeCopy");
    parse_ir = dlsym(handle, "LLVMParseIRInContext");
    dispose_module = dlsym(handle, "LLVMDisposeModule");
    plugin = handle;                         /* 最后设：其他线程看到 plugin 时函数指针都已就绪 */
}

static void load(void)
{
    static pthread_once_t once = PTHREAD_ONCE_INIT;
    pthread_once(&once, load_once);          /* 多个线程同时编译着色器时只加载一次 */
}

static void put(char **out, const char *s, size_t n)
{
    memcpy(*out, s, n);
    *out += n;
}

/* 在 [p, end) 处匹配字面量 lit，成功返回其后的位置，否则 NULL */
static const char *eat(const char *p, const char *end, const char *lit)
{
    size_t n = strlen(lit);
    return (size_t)(end - p) >= n && !memcmp(p, lit, n) ? p + n : NULL;
}

/* 至少一位十进制数字，返回其后的位置（value 非空时给出数值），否则 NULL */
static const char *eat_number(const char *p, const char *end, long *value)
{
    long v = 0;
    const char *start = p;
    while (p < end && *p >= '0' && *p <= '9' && p - start < 9)
        v = v * 10 + (*p++ - '0');
    if (p == start || (p < end && *p >= '0' && *p <= '9'))
        return NULL;
    if (value)
        *value = v;
    return p;
}

/* 行内是否有完整的元素 , !"<name>"（前面是逗号，后面是逗号或 }）：只认整个元素，不认前缀/子串 */
static const char *find_element(const char *line, const char *end, const char *name)
{
    char token[64];
    int len = snprintf(token, sizeof token, ", !\"%s\"", name);
    if (len <= 0 || (size_t)len >= sizeof token)
        return NULL;
    for (const char *p = line; (p = memmem(p, (size_t)(end - p), token, (size_t)len)); p++) {
        const char *after = p + len;
        if (after < end && (*after == ',' || *after == '}'))
            return after;
    }
    return NULL;
}

/* 参数元数据行：!N = !{i32 K, !"air.buffer"|!"air.texture"|!"air.sampler", …, !"air.location_index", i32 L, …}，补 air.arg_name。
 * 逐个记号核对：行首 !<数字> = !{i32 <数字>, 紧跟种类元素，结尾是 }；位置号是完整的十进制数。 */
static void name_argument(const char *line, size_t n, char stage, int glsl, char **out)
{
    const char *end = line + n, *p, *kind = NULL, *index;
    char name[64], add[96];
    long location;
    int len;

    p = eat(line, end, "!");
    p = p ? eat_number(p, end, NULL) : NULL;
    p = p ? eat(p, end, " = !{i32 ") : NULL;
    p = p ? eat_number(p, end, NULL) : NULL;
    if (p && eat(p, end, ", !\"air.buffer\","))
        kind = "buffer";
    else if (p && eat(p, end, ", !\"air.texture\","))
        kind = "tex";
    else if (p && eat(p, end, ", !\"air.sampler\","))
        kind = "smp";
    if (!kind || end[-1] != '}' || find_element(line, end, "air.arg_name")) {
        put(out, line, n);
        return;
    }
    index = find_element(line, end, "air.location_index");
    index = index ? eat(index, end, ", i32 ") : NULL;
    if (!index || !eat_number(index, end, &location)) {
        put(out, line, n);
        return;
    }
    if (!strcmp(kind, "buffer")) {
        long ubo = stage == 'f' ? UBO_FRAGMENT : UBO_VERTEX;
        if (location == 0) {
            snprintf(name, sizeof name, "%cs_uniform_buffer", stage);
        } else if (glsl && location >= ubo) {
            snprintf(name, sizeof name, "%cs_ubo_%ld", stage, location - ubo);
        } else {
            put(out, line, n);
            return;
        }
    } else {
        snprintf(name, sizeof name, "%cs_%s_%ld", stage, kind, location);
    }
    put(out, line, n - 1);                                    /* 去掉结尾的 } */
    len = snprintf(add, sizeof add, ", !\"air.arg_name\", !\"%s\"}", name);
    put(out, add, (size_t)len);
}

/* 模块是否是片元着色器：命名元数据 !air.fragment 在行首定义 */
static int is_fragment(const char *text)
{
    return !strncmp(text, "!air.fragment = ", 16) || strstr(text, "\n!air.fragment = ") != NULL;
}

#include "glvm_state.h"

/* 在同一 LLVMContext 里解析 IR 文本；失败打日志、返回 NULL */
static void *parse_text(void *context, const char *text, size_t length)
{
    void *fresh = NULL, *buffer = memory_buffer(text, length, "glvm-relay");      /* 解析会接管 buffer */
    char *error = NULL;
    if (!buffer)
        return NULL;
    if (parse_ir(context, buffer, &fresh, &error) || !fresh) {
        os_log_error(relay_log(), "GL 着色器 IR 重新解析失败：%{public}s", error ? error : "?");
        if (error && dispose_message)
            dispose_message(error);
        return NULL;
    }
    return fresh;
}

/* glsl：只有 GLSL 的非 0 号缓冲是 uniform block；plugin_data 可以为空 */
static void *adapt(void *context, void *module, int glsl, const void *plugin_data, size_t plugin_size)
{
    char *text, *out, *o, *line, *lo, stage;
    void *fresh = NULL;
    size_t length;
    gl_state state;

    if (!module || !print_module || !parse_ir || !memory_buffer)
        return module;
    text = print_module(module);
    if (!text)
        return module;
    length = strlen(text);
    stage = is_fragment(text) ? 'f' : 'v';
    out = malloc(length * 2 + 4096);                          /* 每行最多加一个 arg_name（比行本身短） */
    if (!out) {
        if (dispose_message)
            dispose_message(text);
        return module;
    }
    o = out;
    for (const char *p = text; *p;) {
        const char *newline = strchr(p, '\n');
        size_t n = newline ? (size_t)(newline - p) : strlen(p);
        line = malloc(n + 1);                                 /* 只会变短：@"#main" → @__main */
        if (!line) {
            free(out);
            if (dispose_message)
                dispose_message(text);
            return module;
        }
        lo = line;
        for (size_t i = 0; i < n;) {                          /* @"#main" → @__main（整个带引号的名字，不认前缀） */
            if (i + 8 <= n && !memcmp(p + i, "@\"#main\"", 8)) {
                put(&lo, "@__main", 7);
                i += 8;
            } else {
                *lo++ = p[i++];
            }
        }
        if (lo > line)
            name_argument(line, (size_t)(lo - line), stage, glsl, &o);
        free(line);
        if (!newline)
            break;
        *o++ = '\n';
        p = newline + 1;
    }
    *o = 0;
    if (dispose_message)
        dispose_message(text);
    if (read_state(plugin_data, plugin_size, stage == 'f', &state)) {
        char *lowered = lower_state(out, &state, stage == 'f');
        if (lowered)
            fresh = parse_text(context, lowered, strlen(lowered));
        if (!fresh)
            os_log_error(relay_log(), "%{public}s没能写进着色器，画面会缺这一项", stage == 'f' ? "alpha test " : "用户裁剪面");
        free(lowered);
    }
    if (!fresh)
        fresh = parse_text(context, out, (size_t)(o - out));
    free(out);
    if (dispose_module)
        dispose_module(module);
    return fresh;
}

void oglCodeGenServiceInitialize(void)
{
    load();
    if (plugin_init)
        plugin_init();
    if (desktop_init)
        desktop_init();
}

void oglCodeGenServiceTerminate(void)
{
    load();
    if (plugin_term)
        plugin_term();
    if (desktop_term)
        desktop_term();
}

static void *generate_ir(void *context, const void *data, size_t size, const void *plugin_data, size_t plugin_size)
{
    uint32_t kind;
    int bitcode;
    generate_fn generate;

    load();
    if (!data || size < sizeof kind)
        return NULL;
    memcpy(&kind, data, sizeof kind);
    bitcode = kind == 0 || kind == 0x0B17C0DE;
    generate = bitcode ? plugin_generate : desktop_generate;
    return adapt(context, generate ? generate(context, data, size) : NULL, bitcode || kind == GLSL, plugin_data, plugin_size);
}

void *oglCodeGenServiceGenerateIR(void *context, const void *data, size_t size)
{
    return generate_ir(context, data, size, NULL, 0);
}

void *oglCodeGenServiceGenerateIRWithPluginData(void *context, const void *data, size_t size, const void *plugin_data, size_t plugin_size)
{
    return generate_ir(context, data, size, plugin_data, plugin_size);
}

void *oglCodeGenServiceGenerateIRWithPluginDataAndPluginReturnData(void *context, const void *data, size_t size, const void *plugin_data,
                                                                   size_t plugin_size, void **return_data, size_t *return_size)
{
    if (return_data)
        *return_data = NULL;
    if (return_size)
        *return_size = 0;
    return oglCodeGenServiceGenerateIRWithPluginData(context, data, size, plugin_data, plugin_size);
}
