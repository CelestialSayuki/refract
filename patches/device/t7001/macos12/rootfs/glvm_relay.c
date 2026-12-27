/* OpenGL 走 GPU：iPadOS 的 MTLCompiler 按 iOS 路径 /System/Library/Frameworks/OpenGLES.framework/libGLVMPlugin.dylib 加载
 * GL 着色器插件（把 GL 程序转成 AIR）。本库放在这个路径上，加载真正的插件（iPadOS 的 libGLVMPlugin，ipados.py 放进
 * GPUCompiler.framework/iOS），并做三件事：
 *
 * 1. 补 oglCodeGenServiceGenerateIRWithPluginData / …AndPluginReturnData：macOS 的 OpenGL（AppleMetalOpenGLRenderer）是桌面 GL，
 *    MTLCompiler 对桌面 GL 不检查就调这两个（iOS 插件只服务 GLES，没有）。pluginData 是 GLES 没有的那部分管线状态，iOS 插件
 *    没有接收它的入口，由本文件自己补进生成的 AIR，见 add_state()、flip_point_coord()：
 *    alpha test、用户裁剪面、点的大小、gl_PointCoord 的原点。
 * 2. 入口函数：iOS 插件命名为 "#main"（GLES），macOS 的 OpenGL 按 "__main" 找。
 * 3. 参数名：AppleMetalOpenGLRenderer 按反射里的名字决定绑定什么——下标 0 的 uniform 缓冲叫 vs_/fs_uniform_buffer，纹理
 *    vs_/fs_tex_N，采样器 vs_/fs_smp_N（与 Apple Silicon 上实测的反射一致）。iOS 插件不给名字，渲染器就不送 uniform，
 *    GPU 读未绑定的缓冲，命令缓冲报 Invalid Resource。
 * 2、3 用 LLVM C API 打印模块、改文本、在同一 LLVMContext 里重新解析（iPadOS libLLVM 没导出改 MDNode 操作数的 C 接口）；
 * 解析失败就原样返回插件的模块。
 */
#include <dlfcn.h>
#include <pthread.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PLUGIN "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS/libGLVMPlugin.dylib"

typedef void *(*generate_fn)(void *, const void *, size_t);
static void *plugin;
static void (*plugin_init)(void);
static void (*plugin_term)(void);
static generate_fn plugin_generate;
static char *(*print_module)(void *);
static void (*dispose_message)(char *);
static void *(*memory_buffer)(const char *, size_t, const char *);
static int (*parse_ir)(void *, void *, void **, char **);
static void (*dispose_module)(void *);

static void load_once(void)
{
    void *handle = dlopen(PLUGIN, RTLD_NOW | RTLD_LOCAL);
    if (!handle)
        return;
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
static void name_argument(const char *line, size_t n, char stage, char **out)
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
        if (location != 0) {                                  /* 固定功能的状态缓冲（如 12）不改 */
            put(out, line, n);
            return;
        }
        snprintf(name, sizeof name, "%cs_uniform_buffer", stage);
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

/* pluginData（渲染器 GLDPipelineProgramVariantKey 的内容，112/128 字节 + 列表；逐个状态上机读出来的）：
 *   片元 +4 u16  alpha test 的比较函数（GL_NEVER 0x200 … GL_GEQUAL 0x206），0 = 不用测；+0x6c 列表
 *   顶点 +0xc u8 打开的裁剪面（每位一个）；+0x7c 列表
 *   列表：u16 个数，下一个 4 字节起每项 u32 = 种类（低 4 位）| 字节偏移 << 4
 * 渲染器 setRenderProgramUniforms 按这个列表把值接在程序的 uniform 后面，放进下标 0 的缓冲：
 *   0 点的大小（float）  1 打开的裁剪面（各 float4，按位从低到高）  3 alpha 参考值（float）；其余种类这里用不到。 */
enum { POINT_LOWER_LEFT = 4 };               /* 片元 +1 u8 的位 2：gl_PointCoord 的原点在左下 */
struct state {
    int alpha_func, alpha_at;                /* *_at 为 -1：没有 */
    int planes, planes_at;
    int point_at;
};

static struct state read_state(const uint8_t *data, size_t size, char stage)
{
    struct state st = {0, -1, 0, -1, -1};
    size_t list = stage == 'f' ? 0x6c : 0x7c;
    uint16_t count, func;

    if (!data || size < list + 4)
        return st;
    memcpy(&func, data + 4, 2);
    memcpy(&count, data + list, 2);
    for (size_t i = 0; i < count && list + 8 + 4 * i <= size; i++) {
        uint32_t item;
        memcpy(&item, data + list + 4 + 4 * i, 4);
        if (stage == 'f' && (item & 15) == 3)
            st.alpha_at = (int)(item >> 4);
        if (stage == 'v' && (item & 15) == 1)
            st.planes_at = (int)(item >> 4);
        if (stage == 'v' && (item & 15) == 0)
            st.point_at = (int)(item >> 4);
    }
    if (stage == 'f' && func >= 0x200 && func <= 0x206)
        st.alpha_func = func;
    if (stage == 'v')
        st.planes = data[0xc] & 0x3f;
    return st;
}

struct buf {
    char *p;
    size_t n, cap;
};

static void addn(struct buf *b, const char *s, size_t n)
{
    if (b->n + n + 1 > b->cap) {
        b->cap = (b->n + n + 1) * 2;
        b->p = realloc(b->p, b->cap);
    }
    memcpy(b->p + b->n, s, n);
    b->n += n;
    b->p[b->n] = 0;
}

__attribute__((format(printf, 2, 3))) static void add(struct buf *b, const char *format, ...)
{
    char line[1024];
    va_list ap;
    va_start(ap, format);
    int n = vsnprintf(line, sizeof line, format, ap);
    va_end(ap);
    addn(b, line, (size_t)n < sizeof line ? (size_t)n : sizeof line - 1);
}

/* 元数据节点 !id 的内容（"!{" 之后），没有返回 NULL */
static const char *node(const char *text, int id)
{
    char key[32];
    snprintf(key, sizeof key, "\n!%d = !{", id);
    const char *p = strstr(text, key);
    return p ? p + strlen(key) : NULL;
}

/* 列表节点里第几个子节点含有 what；没有返回 -1。total 收个数 */
static int find_in(const char *text, int list, const char *what, int *total)
{
    const char *p = node(text, list);
    int found = -1, n = 0;
    for (; p && *p && *p != '}' && *p != '\n'; p++)
        if (*p == '!') {
            const char *child = node(text, atoi(p + 1));
            const char *end = child ? strchr(child, '\n') : NULL;
            if (found < 0 && end && memmem(child, (size_t)(end - child), what, strlen(what)))
                found = n;
            n++;
        }
    if (total)
        *total = n;
    return found;
}

static const char *const COMPARE[] = {"false", "olt", "oeq", "ole", "ogt", "une", "oge"};

/* 往 adapt() 出来的模块文本里补 GL 状态；用不着、或格式不认识时返回 NULL（照旧用原模块）。
 *   片元：每个 ret 前比较颜色 0 的 alpha，不通过就 air.discard_fragment。
 *   顶点：返回结构末尾加 air.point_size（A8X 上点的大小只能由顶点函数给，不给是未定义值：点消失或变成一大块）、
 *         air.clip_distance（与裁剪面点积；有 air.clip_vertex 用它，否则用 air.position）。 */
static char *add_state(const char *text, struct state st, char stage)
{
    static const char ENTRY[] = " @__main(";
    int alpha = stage == 'f' && st.alpha_func && (st.alpha_at >= 0 || st.alpha_func == 0x200);
    int point = stage == 'v' && st.point_at >= 0;
    int clip = stage == 'v' && st.planes && st.planes_at >= 0 ? __builtin_popcount((unsigned)st.planes) : 0;
    if (!alpha && !point && !clip)
        return NULL;

    /* define { 类型, … } @__main(参数, …) … { */
    const char *def = strstr(text, "\ndefine {"), *name = def ? strstr(def, ENTRY) : NULL, *args, *close, *body, *stop;
    if (!name || memchr(def + 1, '\n', (size_t)(name - def - 1)))
        return NULL;
    const char *ret = def + 8;
    size_t ret_n = (size_t)(name - ret);
    args = name + strlen(ENTRY);
    int depth = 1, nargs = *args != ')';
    for (close = args; *close && *close != '\n'; close++) {
        if (strchr("([{<", *close))
            depth++;
        else if (strchr(")]}>", *close) && !--depth)
            break;
        else if (*close == ',' && depth == 1)
            nargs++;
    }
    body = *close == ')' ? strchr(close, '\n') : NULL;
    stop = body ? strstr(body, "\n}") : NULL;
    if (!stop || ret[ret_n - 1] != '}')
        return NULL;

    /* !N = !{返回类型 (参数)* @__main, !输出, !输入…} */
    const char *sig = strstr(stop, "* @__main, !"), *sig_line = sig;
    int outputs, inputs, fields;
    if (!sig || sscanf(sig, "* @__main, !%d, !%d", &outputs, &inputs) != 2)
        return NULL;
    while (sig_line > stop && sig_line[-1] != '\n')
        sig_line--;
    find_in(text, outputs, "", &fields);
    int color = find_in(text, outputs, "\"air.render_target\", i32 0,", NULL);
    int position = find_in(text, outputs, "\"air.clip_vertex\"", NULL);
    if (position < 0)
        position = find_in(text, outputs, "\"air.position\"", NULL);
    if (fields < 1 || (alpha && color < 0) || (clip && position < 0))
        return NULL;

    /* 逐个字段的类型 */
    const char *type[64];
    size_t type_n[64];
    int types = 0;
    depth = 0;
    for (const char *p = ret + 2, *from = p; p < ret + ret_n && types < 64; p++) {
        if (strchr("([{<", *p))
            depth++;
        else if (depth && strchr(")]}>", *p))
            depth--;
        else if (!depth && (*p == ',' || *p == '}')) {
            type[types] = from;
            type_n[types++] = (size_t)(p - from) - (*p == '}');
            from = p + 2;
        }
    }
#define IS_FLOAT4(i) (type_n[i] == 11 && !memcmp(type[i], "<4 x float>", 11))
    if (types != fields || (alpha && !IS_FLOAT4(color)) || (clip && !IS_FLOAT4(position)))
        return NULL;

    /* 值接在程序常量后面：GLSL/ARB 程序在下标 0（名字见 name_argument），固定功能生成的程序在下标 12（插件总会声明）。
     * 渲染器只认一个这样的缓冲，所以已有的必须接着用，大小也要改大；都没有才在下标 0 加一个。 */
    int slot = -1, base = 0, need = 0;
    const char *own = NULL, *own_size = NULL;
    char value[32], label[32];
    snprintf(label, sizeof label, "\"%cs_uniform_buffer\"", stage);
    slot = find_in(text, inputs, label, NULL);
    if (slot < 0)
        slot = find_in(text, inputs, "!\"air.location_index\", i32 12, i32 1, !\"air.read\"", NULL);
    if (slot >= 0) {
        const char *p = node(text, inputs);
        for (int i = 0; i < slot; i++)
            p = strchr(p, ',') + 1;
        own = node(text, atoi(strchr(p, '!') + 1));
        own_size = own ? strstr(own, "!\"air.buffer_size\", i32 ") : NULL;
        if (!own_size || own_size > strchr(own, '\n'))
            return NULL;
        own_size += 24;
        base = (atoi(own_size) + 15) & ~15;
        snprintf(value, sizeof value, "%%%d", atoi(own + 4));
    } else {
        strcpy(value, "%refract_state");
    }
    need = alpha ? st.alpha_at + 4 : 0;
    if (point && st.point_at + 4 > need)
        need = st.point_at + 4;
    if (clip && st.planes_at + 16 * clip > need)
        need = st.planes_at + 16 * clip;
    need = (base + need + 15) & ~15;

    struct buf b = {0}, t = {0}, a = {0};
    addn(&t, ret, ret_n - 2);
    if (point)
        add(&t, ", float");
    if (clip)
        add(&t, ", [%d x float]", clip);
    add(&t, " }");
    addn(&a, args, (size_t)(close - args));
    if (slot < 0)
        add(&a, "%s<4 x float> addrspace(2)*", nargs ? ", " : "");

    addn(&b, text, (size_t)(ret - text));
    addn(&b, t.p, t.n);
    add(&b, "%s", ENTRY);
    addn(&b, a.p, a.n);
    if (slot < 0)
        add(&b, " %s", value);
    int k = 0;
    for (const char *p = close; p < stop;) {
        const char *end = strchr(p, '\n');
        const char *x = end - p > 6 && !memcmp(p, "  ret ", 6) ? p + 6 + ret_n + 1 : NULL;
        if (!x || x >= end) {
            addn(&b, p, (size_t)(end - p) + 1);
            p = end + 1;
            continue;
        }
        int xn = (int)(end - x), rn = (int)ret_n;
        k++;
        if (alpha) {
            add(&b, "  %%rs%d.c = extractvalue %.*s %.*s, %d\n  %%rs%d.a = extractelement <4 x float> %%rs%d.c, i32 3\n", k, rn, ret, xn, x, color, k, k);
            add(&b, "  %%rs%d.p = bitcast <4 x float> addrspace(2)* %s to float addrspace(2)*\n", k, value);
            add(&b, "  %%rs%d.q = getelementptr float, float addrspace(2)* %%rs%d.p, i64 %d\n", k, k, (base + (st.alpha_at < 0 ? 0 : st.alpha_at)) / 4);
            add(&b, "  %%rs%d.r = load float, float addrspace(2)* %%rs%d.q, align 4\n", k, k);
            add(&b, "  %%rs%d.t = fcmp %s float %%rs%d.a, %%rs%d.r\n", k, COMPARE[st.alpha_func - 0x200], k, k);
            add(&b, "  br i1 %%rs%d.t, label %%rs%d.ok, label %%rs%d.no\n\nrs%d.no:\n  call void @air.discard_fragment()\n  br label %%rs%d.ok\n\nrs%d.ok:\n", k, k, k, k, k, k);
            addn(&b, p, (size_t)(end - p) + 1);
        } else {
            char last[32] = "undef";
            for (int i = 0; i < fields; i++) {
                add(&b, "  %%rs%d.g%d = extractvalue %.*s %.*s, %d\n", k, i, rn, ret, xn, x, i);
                add(&b, "  %%rs%d.i%d = insertvalue %s %s, %.*s %%rs%d.g%d, %d\n", k, i, t.p, last, (int)type_n[i], type[i], k, i, i);
                snprintf(last, sizeof last, "%%rs%d.i%d", k, i);
            }
            if (point) {
                add(&b, "  %%rs%d.p = bitcast <4 x float> addrspace(2)* %s to float addrspace(2)*\n", k, value);
                add(&b, "  %%rs%d.q = getelementptr float, float addrspace(2)* %%rs%d.p, i64 %d\n", k, k, (base + st.point_at) / 4);
                add(&b, "  %%rs%d.r = load float, float addrspace(2)* %%rs%d.q, align 4\n", k, k);
                add(&b, "  %%rs%d.s = insertvalue %s %s, float %%rs%d.r, %d\n", k, t.p, last, k, fields);
                snprintf(last, sizeof last, "%%rs%d.s", k);
            }
            for (int c = 0; c < clip; c++) {
                /* 与点的大小同时出现时，裁剪面从偏移 4 开始，没有按 16 字节对齐：逐个分量读 */
                add(&b, "  %%rs%d.cp%d = bitcast <4 x float> addrspace(2)* %s to float addrspace(2)*\n", k, c, value);
                for (int e = 0; e < 4; e++) {
                    add(&b, "  %%rs%d.ca%d.%d = getelementptr float, float addrspace(2)* %%rs%d.cp%d, i64 %d\n", k, c, e, k, c, (base + st.planes_at) / 4 + 4 * c + e);
                    add(&b, "  %%rs%d.cb%d.%d = load float, float addrspace(2)* %%rs%d.ca%d.%d, align 4\n", k, c, e, k, c, e);
                    if (e)
                        add(&b, "  %%rs%d.cv%d.%d = insertelement <4 x float> %%rs%d.cv%d.%d, float %%rs%d.cb%d.%d, i32 %d\n", k, c, e, k, c, e - 1, k, c, e, e);
                    else
                        add(&b, "  %%rs%d.cv%d.0 = insertelement <4 x float> undef, float %%rs%d.cb%d.0, i32 0\n", k, c, k, c);
                }
                add(&b, "  %%rs%d.cd%d = call float @air.dot.v4f32(<4 x float> %%rs%d.g%d, <4 x float> %%rs%d.cv%d.3)\n", k, c, k, position, k, c);
                add(&b, "  %%rs%d.ci%d = insertvalue %s %s, float %%rs%d.cd%d, %d, %d\n", k, c, t.p, last, k, c, fields + point, c);
                snprintf(last, sizeof last, "%%rs%d.ci%d", k, c);
            }
            add(&b, "  ret %s %s\n", t.p, last);
        }
        p = end + 1;
    }
    addn(&b, "}\n", 2);
    if (alpha && !strstr(text, "@air.discard_fragment("))
        add(&b, "\ndeclare void @air.discard_fragment()\n");
    if (clip && !strstr(text, "@air.dot.v4f32("))
        add(&b, "\ndeclare float @air.dot.v4f32(<4 x float>, <4 x float>)\n");

    /* 其余部分逐行照抄，只改入口签名、输出表、输入表 */
    char out_key[32], in_key[32];
    int out_n = snprintf(out_key, sizeof out_key, "!%d = !{", outputs), in_n = snprintf(in_key, sizeof in_key, "!%d = !{", inputs);
    for (const char *p = stop + 3; *p;) {
        const char *end = strchr(p, '\n');
        size_t n = end ? (size_t)(end - p) : strlen(p);
        if (p == sig_line) {
            addn(&b, p, (size_t)(strstr(p, "!{") + 2 - p));
            addn(&b, t.p, t.n);
            add(&b, " (");
            addn(&b, a.p, a.n);
            add(&b, ")");
            addn(&b, sig, (size_t)(p + n - sig));
        } else if ((point || clip) && !strncmp(p, out_key, (size_t)out_n)) {
            addn(&b, p, n - 1);
            if (point)
                add(&b, ", !900001");
            if (clip)
                add(&b, ", !900002");
            add(&b, "}");
        } else if (slot < 0 && !strncmp(p, in_key, (size_t)in_n)) {
            addn(&b, p, n - 1);
            add(&b, "%s!900003}", nargs ? ", " : "");
        } else if (own_size > p && own_size < p + n) {
            addn(&b, p, (size_t)(own_size - p));
            add(&b, "%d", need);
            addn(&b, strchr(own_size, ','), (size_t)(p + n - strchr(own_size, ',')));
        } else {
            addn(&b, p, n);
        }
        addn(&b, "\n", 1);
        p += n + (end != NULL);
    }
    if (point)
        add(&b, "!900001 = !{!\"air.point_size\", !\"air.arg_type_name\", !\"float\"}\n");
    if (clip)
        add(&b, "!900002 = !{!\"air.clip_distance\", !\"air.clip_distance_array_size\", i32 %d, !\"air.arg_type_name\", !\"float\"}\n", clip);
    if (slot < 0)
        add(&b, "!900003 = !{i32 %d, !\"air.buffer\", !\"air.buffer_size\", i32 %d, !\"air.location_index\", i32 0, i32 1, !\"air.read\", !\"air.arg_name\", !%s}\n", nargs, need, label);
    free(t.p);
    free(a.p);
    return b.p;
}

/* gl_PointCoord 的原点改到左下（GL_POINT_SPRITE_COORD_ORIGIN = GL_LOWER_LEFT）：入口处算出 (x, 1 - y)，函数体里原来的参数都换成它。
 * 没有这个输入、或格式不认识时返回 NULL。 */
static char *flip_point_coord(const char *text)
{
    const char *def = strstr(text, "\ndefine {"), *body = def ? strchr(def + 1, '\n') : NULL, *stop = body ? strstr(body, "\n}") : NULL;
    const char *sig = stop ? strstr(stop, "* @__main, !") : NULL;
    int outputs, inputs, index;
    if (!sig || sscanf(sig, "* @__main, !%d, !%d", &outputs, &inputs) != 2 || (index = find_in(text, inputs, "\"air.point_coord\"", NULL)) < 0)
        return NULL;
    const char *own = node(text, inputs);
    for (int i = 0; i < index; i++)
        own = strchr(own, ',') + 1;
    own = node(text, atoi(strchr(own, '!') + 1));
    const char *own_end = strchr(own, '\n');
    if (!own_end || !memmem(own, (size_t)(own_end - own), "!\"float2\"", 9))
        return NULL;
    char arg[16];
    int n = snprintf(arg, sizeof arg, "%%%d", atoi(own + 4));      /* 参数没有名字，按次序编号 */
    /* 第一个基本块带标号时，要放在标号后面 */
    const char *first = strchr(body + 1, '\n');
    if (first && memchr(body + 1, ':', (size_t)(first - body - 1)) && body[1] != ' ')
        body = first;

    struct buf b = {0};
    addn(&b, text, (size_t)(body + 1 - text));
    add(&b, "  %%rspc.y = extractelement <2 x float> %s, i32 1\n  %%rspc.f = fsub float 1.000000e+00, %%rspc.y\n"
            "  %%rspc = insertelement <2 x float> %s, float %%rspc.f, i32 1\n", arg, arg);
    const char *from = body + 1;
    for (const char *p = from; p < stop; p++)
        if (*p == '%' && !strncmp(p, arg, (size_t)n) && !(p[n] >= '0' && p[n] <= '9')) {
            addn(&b, from, (size_t)(p - from));
            add(&b, "%%rspc");
            from = p + n;
        }
    addn(&b, from, strlen(from));
    return b.p;
}

/* 解析成功返回新模块；失败返回 NULL */
static void *parse(void *context, const char *text, size_t length)
{
    void *fresh = NULL, *buffer = memory_buffer(text, length, "glvm-relay");   /* 解析会接管 buffer */
    char *error = NULL;
    if (parse_ir(context, buffer, &fresh, &error)) {
        if (error && dispose_message)
            dispose_message(error);
        return NULL;
    }
    return fresh;
}

static void *adapt(void *context, void *module, const void *data, size_t data_size)
{
    char *text, *out, *o, *line, *lo, *full, stage;
    void *fresh = NULL;
    size_t length;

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
            name_argument(line, (size_t)(lo - line), stage, &o);
        free(line);
        if (!newline)
            break;
        *o++ = '\n';
        p = newline + 1;
    }
    *o = 0;
    if (dispose_message)
        dispose_message(text);
    if (stage == 'f' && data && data_size > 1 && ((const uint8_t *)data)[1] & POINT_LOWER_LEFT) {
        full = flip_point_coord(out);
        if (full) {
            fresh = parse(context, full, strlen(full));       /* 先确认解析得了，才拿它接着补 */
            if (fresh) {
                if (dispose_module)
                    dispose_module(fresh);
                fresh = NULL;
                free(out);
                out = full;
                o = out + strlen(out);
            } else {
                free(full);
            }
        }
    }
    full = add_state(out, read_state(data, data_size, stage), stage);
    if (full) {
        fresh = parse(context, full, strlen(full));
        free(full);
    }
    if (!fresh)                                               /* 没有要补的，或补出来的解析不了：用基本的 */
        fresh = parse(context, out, (size_t)(o - out));
    free(out);
    if (!fresh)
        return module;
    if (dispose_module)
        dispose_module(module);
    return fresh;
}

void oglCodeGenServiceInitialize(void)
{
    load();
    if (plugin_init)
        plugin_init();
}

void oglCodeGenServiceTerminate(void)
{
    load();
    if (plugin_term)
        plugin_term();
}

static void *generate(void *context, const void *data, size_t size, const void *plugin_data, size_t plugin_size)
{
    load();
    return adapt(context, plugin_generate ? plugin_generate(context, data, size) : NULL, plugin_data, plugin_size);
}

void *oglCodeGenServiceGenerateIR(void *context, const void *data, size_t size)
{
    return generate(context, data, size, NULL, 0);
}

void *oglCodeGenServiceGenerateIRWithPluginData(void *context, const void *data, size_t size, const void *plugin_data, size_t plugin_size)
{
    return generate(context, data, size, plugin_data, plugin_size);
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
