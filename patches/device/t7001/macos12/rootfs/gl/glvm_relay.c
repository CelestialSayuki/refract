/* OpenGL 走 GPU：iPadOS 的 MTLCompiler 按 iOS 路径 /System/Library/Frameworks/OpenGLES.framework/libGLVMPlugin.dylib 加载
 * GL 着色器插件（把 GL 程序转成 AIR）。本库放在这个路径上，加载真正的插件（iPadOS 的 libGLVMPlugin，ipados.py 放进
 * GPUCompiler.framework/iOS），并做三件事：
 *
 * 1. 补 oglCodeGenServiceGenerateIRWithPluginData / …AndPluginReturnData：macOS 的 OpenGL（AppleMetalOpenGLRenderer）是桌面 GL，
 *    MTLCompiler 对桌面 GL 不检查就调这两个（iOS 插件只服务 GLES，没有）。pluginData 是 GLES 没有的那部分管线状态，iOS 插件
 *    没有接收它的入口，由本文件自己补进生成的 AIR，见 add_state()、flip_point_coord()：
 *    alpha test、用户裁剪面、点的大小、gl_PointCoord 的原点、平滑点和平滑线、虚线和多边形点画、
 *    窗口里 gl_FragCoord 和 dFdy 的上下方向、CPU 处理过的顶点的坐标换算。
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
 *   0 点的大小（float）  1 打开的裁剪面（各 float4，按位从低到高）  3 alpha 参考值（float）
 *   5 窗口坐标换回裁剪坐标的系数（float4，顶点；渲染器在 CPU 上处理顶点时才有，见 add_unproject）
 *   4 画面的高度（float，片元；画窗口时才有）  7 平滑线的线宽的一半（float，片元）
 *   8 虚线的倍数和 16 位图案（各 u32，片元）  9 多边形点画的图案（32 个 u32，片元）；其余种类这里用不到。
 *   状态字（u32，片元 +0，顶点 +8）的位 0 平滑点、位 1 平滑线、位 2 虚线、位 3 多边形点画，只在画对应的图元时置位。 */
enum { POINT_LOWER_LEFT = 4 };               /* 片元 +1 u8 的位 2：gl_PointCoord 的原点在左下 */
enum { SMOOTH_POINT = 1, SMOOTH_LINE = 2, DASHED_LINE = 4, DOTTED_POLYGON = 8 };
enum { DASH_BUFFER = 3 };                    /* 画虚线时渲染器在 CPU 上处理顶点，把每个顶点沿线走了多远（float）放在顶点缓冲这一格 */
enum { VIEWPORT_BUFFER = 30 };               /* 片元的这一格由 agx_shim.c 放 Metal 的视口：x、y、宽、高（float4） */
struct state {
    int alpha_func, alpha_at;                /* *_at 为 -1：没有 */
    int planes, planes_at;
    int point_at;
    int flags, line_at, height_at, dash_at, dots_at, window_at;
};

static struct state read_state(const uint8_t *data, size_t size, char stage)
{
    struct state st = {0, -1, 0, -1, -1, 0, -1, -1, -1, -1, -1};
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
        if (stage == 'f' && (item & 15) == 7)
            st.line_at = (int)(item >> 4);
        if (stage == 'f' && (item & 15) == 4)
            st.height_at = (int)(item >> 4);
        if (stage == 'f' && (item & 15) == 8)
            st.dash_at = (int)(item >> 4);
        if (stage == 'f' && (item & 15) == 9)
            st.dots_at = (int)(item >> 4);
        if (stage == 'v' && (item & 15) == 1)
            st.planes_at = (int)(item >> 4);
        if (stage == 'v' && (item & 15) == 5)
            st.window_at = (int)(item >> 4);
        if (stage == 'v' && (item & 15) == 0)
            st.point_at = (int)(item >> 4);
    }
    if (stage == 'f' && func >= 0x200 && func <= 0x206)
        st.alpha_func = func;
    if (stage == 'v')
        st.planes = data[0xc] & 0x3f;
    st.flags = data[stage == 'f' ? 0 : 8] & 15;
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

/* 列表节点 list 里带 what 的参数的编号（它的节点以 i32 编号 开头）；没有返回 -1 */
static int argument(const char *text, int list, const char *what)
{
    int index = find_in(text, list, what, NULL);
    const char *p = index < 0 ? NULL : node(text, list);
    for (int i = 0; p && i < index; i++)
        p = strchr(p, ',') + 1;
    p = p ? node(text, atoi(strchr(p, '!') + 1)) : NULL;
    return p ? atoi(p + 4) : -1;
}

/* 平滑点、平滑线在这个像素上的覆盖率 %rsc（0–1），算法与 Mac 逐像素对过：
 *   点：半径 + 0.5 - 到圆心的距离。顶点那边已把点放大 1 像素，好画出圆边外侧的半个像素（Mac 不放大，最外一圈会被切掉一点）；
 *       边长由 gl_PointCoord 的变化率得出。
 *   线：半线宽 + 0.5 - 到中线的距离，偏横的线竖着量、偏竖的横着量（渲染器已把线宽加 1）。中线上的点由顶点的裁剪坐标插值得出，
 *       带着 w 插值，换矩阵、被裁掉一截都对。 */
static void add_coverage(struct buf *b, int line, const char *coord, const char *position, const char *value, int half_at)
{
    if (!line) {
        add(b, "  %%rsc.d = call <2 x float> @air.dfdx.v2f32(<2 x float> %s)\n  %%rsc.e = extractelement <2 x float> %%rsc.d, i32 0\n"
               "  %%rsc.g = fsub float 0.000000e+00, %%rsc.e\n  %%rsc.h = fcmp olt float %%rsc.e, 0.000000e+00\n"
               "  %%rsc.k = select i1 %%rsc.h, float %%rsc.g, float %%rsc.e\n  %%rsc.s = fdiv float 1.000000e+00, %%rsc.k\n", coord);
        for (int i = 0; i < 2; i++)
            add(b, "  %%rsc.a%d = extractelement <2 x float> %s, i32 %d\n  %%rsc.b%d = fsub float %%rsc.a%d, 5.000000e-01\n"
                   "  %%rsc.c%d = fmul float %%rsc.b%d, %%rsc.s\n  %%rsc.q%d = fmul float %%rsc.c%d, %%rsc.c%d\n", i, coord, i, i, i, i, i, i, i, i);
        add(b, "  %%rsc.u = fadd float %%rsc.q0, %%rsc.q1\n  %%rsc.dist = call float @air.sqrt.f32(float %%rsc.u)\n"
               "  %%rsc.edge = fmul float %%rsc.s, 5.000000e-01\n");
    } else {
        add(b, "  %%rsc.v = load <4 x float>, <4 x float> addrspace(2)* %%refract_viewport, align 16\n"
               "  %%rsc.w = extractelement <4 x float> %%refract_line, i32 3\n");
        for (int i = 0; i < 2; i++)                           /* 窗口坐标 = 起点 + 大小 × (0.5 ± 0.5 × 裁剪坐标 / w)，y 朝下 */
            add(b, "  %%rsc.a%d = extractelement <4 x float> %%refract_line, i32 %d\n  %%rsc.b%d = fdiv float %%rsc.a%d, %%rsc.w\n"
                   "  %%rsc.c%d = fmul float %%rsc.b%d, %s\n  %%rsc.f%d = fadd float %%rsc.c%d, 5.000000e-01\n"
                   "  %%rsc.g%d = extractelement <4 x float> %%rsc.v, i32 %d\n  %%rsc.h%d = extractelement <4 x float> %%rsc.v, i32 %d\n"
                   "  %%rsc.k%d = fmul float %%rsc.f%d, %%rsc.h%d\n  %%rsc.m%d = fadd float %%rsc.k%d, %%rsc.g%d\n"
                   "  %%rsc.p%d = extractelement <4 x float> %s, i32 %d\n  %%rsc.o%d = fsub float %%rsc.p%d, %%rsc.m%d\n",
                i, i, i, i, i, i, i ? "-5.000000e-01" : "5.000000e-01", i, i, i, i, i, i + 2, i, i, i, i, i, i, i, position, i, i, i, i);
        add(b, "  %%rsc.n = insertelement <2 x float> undef, float %%rsc.m0, i32 0\n  %%rsc.nn = insertelement <2 x float> %%rsc.n, float %%rsc.m1, i32 1\n");
        for (int i = 0; i < 2; i++)                           /* s：往旁边一个像素时中线怎么走 */
            add(b, "  %%rsc.s%d = call <2 x float> @air.dfd%c.v2f32(<2 x float> %%rsc.nn)\n  %%rsc.s%d0 = extractelement <2 x float> %%rsc.s%d, i32 0\n"
                   "  %%rsc.s%d1 = extractelement <2 x float> %%rsc.s%d, i32 1\n  %%rsc.t%d = fmul float %%rsc.s%d%d, %%rsc.s%d%d\n",
                i, "xy"[i], i, i, i, i, i, i, i, i, i);
        add(b, "  %%rsc.flat = fcmp oge float %%rsc.t0, %%rsc.t1\n  %%rsc.along = select i1 %%rsc.flat, float %%rsc.s00, float %%rsc.s11\n"
               "  %%rsc.rise = select i1 %%rsc.flat, float %%rsc.s01, float %%rsc.s10\n  %%rsc.zero = fcmp oeq float %%rsc.along, 0.000000e+00\n"
               "  %%rsc.div = select i1 %%rsc.zero, float 1.000000e+00, float %%rsc.along\n  %%rsc.slope = fdiv float %%rsc.rise, %%rsc.div\n"
               "  %%rsc.oa = select i1 %%rsc.flat, float %%rsc.o0, float %%rsc.o1\n  %%rsc.oc = select i1 %%rsc.flat, float %%rsc.o1, float %%rsc.o0\n"
               "  %%rsc.od = fmul float %%rsc.oa, %%rsc.slope\n  %%rsc.oe = fsub float %%rsc.oc, %%rsc.od\n  %%rsc.of = fsub float 0.000000e+00, %%rsc.oe\n"
               "  %%rsc.neg = fcmp olt float %%rsc.oe, 0.000000e+00\n  %%rsc.dist = select i1 %%rsc.neg, float %%rsc.of, float %%rsc.oe\n");
        add(b, "  %%rsc.ha = bitcast <4 x float> addrspace(2)* %s to float addrspace(2)*\n"
               "  %%rsc.hb = getelementptr float, float addrspace(2)* %%rsc.ha, i64 %d\n"
               "  %%rsc.hc = load float, float addrspace(2)* %%rsc.hb, align 4\n  %%rsc.edge = fadd float %%rsc.hc, 5.000000e-01\n", value, half_at / 4);
    }
    add(b, "  %%rsc.x = fsub float %%rsc.edge, %%rsc.dist\n  %%rsc.lo = fcmp ogt float %%rsc.x, 0.000000e+00\n"
           "  %%rsc.y = select i1 %%rsc.lo, float %%rsc.x, float 0.000000e+00\n  %%rsc.hi = fcmp olt float %%rsc.y, 1.000000e+00\n"
           "  %%rsc = select i1 %%rsc.hi, float %%rsc.y, float 1.000000e+00\n");
}

/* 从状态缓冲 value 的第 at 字节读一个 type（float 或 i32）到 %name；index 非空时再往后数这么多个 */
static void add_load(struct buf *b, const char *name, const char *type, const char *value, int at, const char *index)
{
    add(b, "  %%%s.p = bitcast <4 x float> addrspace(2)* %s to %s addrspace(2)*\n"
           "  %%%s.q = getelementptr %s, %s addrspace(2)* %%%s.p, i64 %d\n", name, value, type, name, type, type, name, at / 4);
    if (index)
        add(b, "  %%%s.i = zext i32 %s to i64\n  %%%s.s = getelementptr %s, %s addrspace(2)* %%%s.q, i64 %%%s.i\n", name, index, name, type, type, name, name);
    add(b, "  %%%s = load %s, %s addrspace(2)* %%%s.%c, align 4\n", name, type, type, name, index ? 's' : 'q');
}

/* 渲染器在 CPU 上处理顶点时（虚线、几何着色器、变换反馈、线框……）给的位置是窗口坐标 x、y、深度和 1/w，y 朝上；视口设成整个
 * 画面，上下翻转也在视口里。GPU 照常做视口变换，所以换回裁剪坐标：(坐标 × 系数 - 1) × w。%rsN.gI 是原来的位置，结果是 %rsN.u */
static void add_unproject(struct buf *b, int k, int position, const char *value, int at)
{
    add(b, "  %%rs%d.u3 = extractelement <4 x float> %%rs%d.g%d, i32 3\n  %%rs%d.uw = fdiv float 1.000000e+00, %%rs%d.u3\n", k, k, position, k, k);
    for (int i = 0; i < 3; i++) {
        char name[24];
        snprintf(name, sizeof name, "rs%d.k%d", k, i);
        add_load(b, name, "float", value, at + 4 * i, NULL);
        add(b, "  %%rs%d.ua%d = extractelement <4 x float> %%rs%d.g%d, i32 %d\n  %%rs%d.ub%d = fmul float %%rs%d.ua%d, %%rs%d.k%d\n"
               "  %%rs%d.uc%d = fsub float %%rs%d.ub%d, 1.000000e+00\n  %%rs%d.ud%d = fmul float %%rs%d.uc%d, %%rs%d.uw\n",
            k, i, k, position, i, k, i, k, i, k, i, k, i, k, i, k, i, k, i, k);
    }
    add(b, "  %%rs%d.ue0 = insertelement <4 x float> undef, float %%rs%d.ud0, i32 0\n  %%rs%d.ue1 = insertelement <4 x float> %%rs%d.ue0, float %%rs%d.ud1, i32 1\n"
           "  %%rs%d.ue2 = insertelement <4 x float> %%rs%d.ue1, float %%rs%d.ud2, i32 2\n  %%rs%d.u = insertelement <4 x float> %%rs%d.ue2, float %%rs%d.uw, i32 3\n",
        k, k, k, k, k, k, k, k, k, k, k);
}

/* 虚线：沿线走过的距离除以倍数，取 16 位图案里的一位。%rsd 为假的像素丢掉 */
static void add_dash(struct buf *b, const char *value, int at)
{
    add_load(b, "rsd.factor", "i32", value, at, NULL);
    add_load(b, "rsd.pattern", "i32", value, at + 4, NULL);
    add(b, "  %%rsd.f = call float @air.convert.f.f32.u.i32(i32 %%rsd.factor)\n  %%rsd.h = fadd float %%refract_dash, 2.500000e-01\n"
           "  %%rsd.w = call i32 @air.convert.u.i32.f.f32(float %%rsd.h)\n  %%rsd.g = call float @air.convert.f.f32.u.i32(i32 %%rsd.w)\n"
           "  %%rsd.n = fdiv float %%rsd.g, %%rsd.f\n"
           "  %%rsd.i = call i32 @air.convert.u.i32.f.f32(float %%rsd.n)\n  %%rsd.b = and i32 %%rsd.i, 15\n"
           "  %%rsd.v = lshr i32 %%rsd.pattern, %%rsd.b\n  %%rsd.k = and i32 %%rsd.v, 1\n  %%rsd = icmp ne i32 %%rsd.k, 0\n");
}

/* 多边形点画：32 × 32 的图案按 GL 的窗口坐标铺开，一行 4 字节，每字节的高位在左 */
static void add_dots(struct buf *b, const char *position, const char *value, int at, int flipped)
{
    add(b, "  %%rso.x = extractelement <4 x float> %s, i32 0\n  %%rso.y = extractelement <4 x float> %s, i32 1\n", position, position);
    if (flipped)
        add(b, "  %%rso.up = fsub float %%rsheight, %%rso.y\n");
    add(b, "  %%rso.c = call i32 @air.convert.u.i32.f.f32(float %%rso.x)\n  %%rso.r = call i32 @air.convert.u.i32.f.f32(float %%rso.%s)\n"
           "  %%rso.row = and i32 %%rso.r, 31\n  %%rso.col = and i32 %%rso.c, 31\n  %%rso.bit = xor i32 %%rso.col, 7\n", flipped ? "up" : "y");
    add_load(b, "rso.word", "i32", value, at, "%rso.row");
    add(b, "  %%rso.v = lshr i32 %%rso.word, %%rso.bit\n  %%rso.k = and i32 %%rso.v, 1\n  %%rso = icmp ne i32 %%rso.k, 0\n");
}

/* 函数体里编号为 arg 的参数都换成 name（由调用方在入口处定义） */
static char *rename_argument(const char *text, int arg, const char *name)
{
    const char *def = strstr(text, "\ndefine {"), *body = def ? strchr(def + 1, '\n') : NULL, *stop = body ? strstr(body, "\n}") : NULL;
    char old[16];
    int n = snprintf(old, sizeof old, "%%%d", arg);
    if (!stop)
        return NULL;
    struct buf b = {0};
    const char *from = text;
    for (const char *p = body; p < stop; p++)
        if (*p == '%' && !strncmp(p, old, (size_t)n) && !(p[n] >= '0' && p[n] <= '9')) {
            addn(&b, from, (size_t)(p - from));
            add(&b, "%s", name);
            from = p + n;
        }
    addn(&b, from, strlen(from));
    return b.p;
}

/* 输出表里第 index 项是不是颜色 */
static int is_color(const char *text, int outputs, int index)
{
    const char *p = node(text, outputs), *end;
    for (int i = 0; i < index; i++)
        p = strchr(p, ',') + 1;
    p = node(text, atoi(strchr(p, '!') + 1));
    end = strchr(p, '\n');
    return end && memmem(p, (size_t)(end - p), "\"air.render_target\"", 19) != NULL;
}

static const char *const COMPARE[] = {"false", "olt", "oeq", "ole", "ogt", "une", "oge"};

/* 往 adapt() 出来的模块文本里补 GL 状态；用不着、或格式不认识时返回 NULL（照旧用原模块）。
 *   片元：虚线和多边形点画丢掉图案里空着的像素；flipped 时定义 %rsplace（见 add_state）；开了平滑时，入口处算出覆盖率，每个 ret 前乘进各个颜色的 alpha；然后比较颜色 0 的 alpha，不通过就 air.discard_fragment。
 *   顶点：返回结构末尾加 air.point_size（A8X 上点的大小只能由顶点函数给，不给是未定义值：点消失或变成一大块）、
 *         air.clip_distance（与裁剪面点积；有 air.clip_vertex 用它，否则用 air.position）、平滑线要的裁剪坐标、
 *         虚线走过的距离。 */
static char *add_state_to(const char *text, struct state st, char stage, int flipped)
{
    static const char ENTRY[] = " @__main(";
    int alpha = stage == 'f' && st.alpha_func && (st.alpha_at >= 0 || st.alpha_func == 0x200);
    int point = stage == 'v' && st.point_at >= 0;
    int clip = stage == 'v' && st.planes && st.planes_at >= 0 ? __builtin_popcount((unsigned)st.planes) : 0;
    int round = st.flags & SMOOTH_POINT, line = !round && (st.flags & SMOOTH_LINE) && (stage == 'v' || st.line_at >= 0);
    int dash = (st.flags & DASHED_LINE) && (stage == 'v' || st.dash_at >= 0), dots = stage == 'f' && (st.flags & DOTTED_POLYGON) && st.dots_at >= 0;
    int height = stage == 'f' && st.height_at >= 0 && (flipped || dots), window = stage == 'v' && st.window_at >= 0;
    if (!window && !alpha && !point && !clip && !round && !line && !dash && !dots && !height)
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
    int clipped = find_in(text, outputs, "\"air.position\"", NULL), sized = round && !point ? find_in(text, outputs, "\"air.point_size\"", NULL) : -1;
    if (fields < 1 || (alpha && color < 0) || (clip && position < 0) || (((stage == 'v' && line) || window) && clipped < 0))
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
    if (types != fields || (alpha && !IS_FLOAT4(color)) || (clip && !IS_FLOAT4(position)) || (((stage == 'v' && line) || window) && !IS_FLOAT4(clipped)))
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
    int state = slot < 0 && (alpha || point || clip || window || (stage == 'f' && (line || dash || dots || height)));     /* 要自己加这个缓冲 */
    /* 平滑要的片元输入：程序自己已经用了就接着用 */
    char coord[24] = "%refract_coord", place[24] = "%refract_position";
    int has_coord = stage == 'f' && round ? argument(text, inputs, "\"air.point_coord\"") : -1;
    int has_place = stage == 'f' && (line || dots || flipped) ? argument(text, inputs, "\"air.position\"") : -1;
    if (has_coord >= 0)
        snprintf(coord, sizeof coord, "%%%d", has_coord);
    if (has_place >= 0)
        snprintf(place, sizeof place, "%%%d", has_place);
    need = alpha ? st.alpha_at + 4 : 0;
    if (point && st.point_at + 4 > need)
        need = st.point_at + 4;
    if (clip && st.planes_at + 16 * clip > need)
        need = st.planes_at + 16 * clip;
    if (stage == 'f' && line && st.line_at + 4 > need)
        need = st.line_at + 4;
    if (window && st.window_at + 16 > need)
        need = st.window_at + 16;
    if (height && st.height_at + 4 > need)
        need = st.height_at + 4;
    if (stage == 'f' && dash && st.dash_at + 8 > need)
        need = st.dash_at + 8;
    if (dots && st.dots_at + 128 > need)
        need = st.dots_at + 128;
    need = need ? (base + need + 15) & ~15 : base;

    struct buf b = {0}, t = {0}, a = {0};
    addn(&t, ret, ret_n - 2);
    if (point)
        add(&t, ", float");
    if (clip)
        add(&t, ", [%d x float]", clip);
    if (stage == 'v' && line)
        add(&t, ", <4 x float>");
    if (stage == 'v' && dash)
        add(&t, ", float");
    add(&t, " }");
    addn(&a, args, (size_t)(close - args));
    /* 加的参数：类型写进签名和元数据，名字只写进定义；编号接在原来的后面 */
    struct buf defs = {0}, list = {0}, nodes = {0};
    int added = 0;
    addn(&defs, args, (size_t)(close - args));
#define ADD_ARGUMENT(type, name, id, ...) do { \
        const char *comma = nargs + added ? ", " : ""; \
        add(&a, "%s" type, comma); \
        add(&defs, "%s" type " %s", comma, name); \
        add(&list, "%s!" #id, comma); \
        add(&nodes, "!" #id " = !{i32 %d, ", nargs + added++); \
        add(&nodes, __VA_ARGS__); \
    } while (0)
    if (state)
        ADD_ARGUMENT("<4 x float> addrspace(2)*", value, 900003,
                     "!\"air.buffer\", !\"air.buffer_size\", i32 %d, !\"air.location_index\", i32 0, i32 1, !\"air.read\", !\"air.arg_name\", !%s}\n", need, label);
    if (stage == 'f' && round && has_coord < 0)
        ADD_ARGUMENT("<2 x float>", coord, 900004, "!\"air.point_coord\", !\"air.arg_type_name\", !\"float2\", !\"air.arg_name\", !\"refract_coord\"}\n");
    if (stage == 'f' && (line || dots) && has_place < 0)
        ADD_ARGUMENT("<4 x float>", place, 900005, "!\"air.position\", !\"air.center\", !\"air.no_perspective\", !\"air.arg_type_name\", !\"float4\", !\"air.arg_name\", !\"refract_position\"}\n");
    if (stage == 'f' && line) {
        ADD_ARGUMENT("<4 x float>", "%refract_line", 900006,
                     "!\"air.fragment_input\", !\"user(refract_line)\", !\"air.center\", !\"air.perspective\", !\"air.arg_type_name\", !\"float4\", !\"air.arg_name\", !\"refract_line\"}\n");
        ADD_ARGUMENT("<4 x float> addrspace(2)*", "%refract_viewport", 900007,
                     "!\"air.buffer\", !\"air.buffer_size\", i32 16, !\"air.location_index\", i32 %d, i32 1, !\"air.read\", !\"air.arg_type_size\", i32 16, "
                     "!\"air.arg_type_align_size\", i32 16, !\"air.arg_type_name\", !\"float4\", !\"air.arg_name\", !\"refract_viewport\"}\n", VIEWPORT_BUFFER);
    }
    if (stage == 'f' && dash)
        ADD_ARGUMENT("float", "%refract_dash", 900009,
                     "!\"air.fragment_input\", !\"user(refract_dash)\", !\"air.center\", !\"air.no_perspective\", !\"air.arg_type_name\", !\"float\", !\"air.arg_name\", !\"refract_dash\"}\n");
    char vertex[24] = "%refract_vertex";
    int has_vertex = stage == 'v' && dash ? argument(text, inputs, "\"air.vertex_id\"") : -1;
    if (has_vertex >= 0)
        snprintf(vertex, sizeof vertex, "%%%d", has_vertex);
    if (stage == 'v' && dash) {
        if (has_vertex < 0)
            ADD_ARGUMENT("i32", vertex, 900010, "!\"air.vertex_id\", !\"air.arg_type_name\", !\"uint\", !\"air.arg_name\", !\"refract_vertex\"}\n");
        ADD_ARGUMENT("float addrspace(2)*", "%refract_dashes", 900011,
                     "!\"air.buffer\", !\"air.location_index\", i32 %d, i32 1, !\"air.read\", !\"air.arg_type_size\", i32 4, "
                     "!\"air.arg_type_align_size\", i32 4, !\"air.arg_type_name\", !\"float\", !\"air.arg_name\", !\"refract_dashes\"}\n", DASH_BUFFER);
    }

    addn(&b, text, (size_t)(ret - text));
    addn(&b, t.p, t.n);
    add(&b, "%s", ENTRY);
    if (defs.n)
        addn(&b, defs.p, defs.n);
    int k = 0;
    /* 覆盖率在入口处算（求变化率不能放在分支里）。第一个基本块带标号时，要放在标号后面 */
    const char *start = body + 1, *second = strchr(start, '\n');
    if (*start != ' ' && second && memchr(start, ':', (size_t)(second - start)))
        start = second + 1;
    for (const char *p = close; p < stop;) {
        const char *end = strchr(p, '\n');
        if (p == start && height)
            add_load(&b, "rsheight", "float", value, base + st.height_at, NULL);
        if (p == start && flipped)
            add(&b, "  %%rsplace.y = extractelement <4 x float> %s, i32 1\n  %%rsplace.f = fsub float %%rsheight, %%rsplace.y\n"
                    "  %%rsplace = insertelement <4 x float> %s, float %%rsplace.f, i32 1\n", place, place);
        if (p == start && stage == 'f' && (round || line))
            add_coverage(&b, line, coord, place, value, base + st.line_at);
        if (p == start && stage == 'f' && dash)
            add_dash(&b, value, base + st.dash_at);
        if (p == start && dots)
            add_dots(&b, place, value, base + st.dots_at, height);
        const char *x = end - p > 6 && !memcmp(p, "  ret ", 6) ? p + 6 + ret_n + 1 : NULL;
        if (!x || x >= end) {
            addn(&b, p, (size_t)(end - p) + 1);
            p = end + 1;
            continue;
        }
        int xn = (int)(end - x), rn = (int)ret_n;
        char shaded[32];
        k++;
        for (int i = 0; stage == 'f' && (round || line) && i < fields; i++) {
            const char *kind = IS_FLOAT4(i) ? "float" : type_n[i] == 10 && !memcmp(type[i], "<4 x half>", 10) ? "half" : NULL;
            if (!kind || !is_color(text, outputs, i))
                continue;
            add(&b, "  %%rs%d.x%d = extractvalue %.*s %.*s, %d\n  %%rs%d.y%d = extractelement <4 x %s> %%rs%d.x%d, i32 3\n", k, i, rn, ret, xn, x, i, k, i, kind, k, i);
            if (*kind == 'h')
                add(&b, "  %%rs%d.f%d = fptrunc float %%rsc to half\n  %%rs%d.z%d = fmul half %%rs%d.y%d, %%rs%d.f%d\n", k, i, k, i, k, i, k, i);
            else
                add(&b, "  %%rs%d.z%d = fmul float %%rs%d.y%d, %%rsc\n", k, i, k, i);
            add(&b, "  %%rs%d.v%d = insertelement <4 x %s> %%rs%d.x%d, %s %%rs%d.z%d, i32 3\n", k, i, kind, k, i, kind, k, i);
            add(&b, "  %%rs%d.w%d = insertvalue %.*s %.*s, <4 x %s> %%rs%d.v%d, %d\n", k, i, rn, ret, xn, x, kind, k, i, i);
            xn = snprintf(shaded, sizeof shaded, "%%rs%d.w%d", k, i);
            x = shaded;
        }
        if (alpha) {
            add(&b, "  %%rs%d.c = extractvalue %.*s %.*s, %d\n  %%rs%d.a = extractelement <4 x float> %%rs%d.c, i32 3\n", k, rn, ret, xn, x, color, k, k);
            add(&b, "  %%rs%d.p = bitcast <4 x float> addrspace(2)* %s to float addrspace(2)*\n", k, value);
            add(&b, "  %%rs%d.q = getelementptr float, float addrspace(2)* %%rs%d.p, i64 %d\n", k, k, (base + (st.alpha_at < 0 ? 0 : st.alpha_at)) / 4);
            add(&b, "  %%rs%d.r = load float, float addrspace(2)* %%rs%d.q, align 4\n", k, k);
            add(&b, "  %%rs%d.t = fcmp %s float %%rs%d.a, %%rs%d.r\n", k, COMPARE[st.alpha_func - 0x200], k, k);
        }
        if (stage == 'f') {
            char test[24];                                    /* 留下这个像素要满足的条件，逐个合起来；圆外的像素也丢掉：没开混合时才是圆的 */
            snprintf(test, sizeof test, "%%rs%d.t", k);
            const char *const tests[] = {alpha ? test : NULL, round ? "%rsc.lo" : NULL, dash ? "%rsd" : NULL, dots ? "%rso" : NULL};
            char keep[24] = "";
            for (int i = 0; i < 4; i++) {
                if (!tests[i])
                    continue;
                if (*keep) {
                    add(&b, "  %%rs%d.m%d = and i1 %s, %s\n", k, i, keep, tests[i]);
                    snprintf(keep, sizeof keep, "%%rs%d.m%d", k, i);
                } else {
                    snprintf(keep, sizeof keep, "%s", tests[i]);
                }
            }
            if (*keep)
                add(&b, "  br i1 %s, label %%rs%d.ok, label %%rs%d.no\n\nrs%d.no:\n  call void @air.discard_fragment()\n  br label %%rs%d.ok\n\nrs%d.ok:\n", keep, k, k, k, k, k);
            add(&b, "  ret %.*s %.*s\n", rn, ret, xn, x);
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
                if (round)                                    /* 圆边外侧还有半个像素，见 add_coverage */
                    add(&b, "  %%rs%d.big = fadd float %%rs%d.r, 1.000000e+00\n", k, k);
                add(&b, "  %%rs%d.s = insertvalue %s %s, float %%rs%d.%s, %d\n", k, t.p, last, k, round ? "big" : "r", fields);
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
            if (window) {
                add_unproject(&b, k, clipped, value, base + st.window_at);
                add(&b, "  %%rs%d.un = insertvalue %s %s, <4 x float> %%rs%d.u, %d\n", k, t.p, last, k, clipped);
                snprintf(last, sizeof last, "%%rs%d.un", k);
            }
            if (sized >= 0) {                                 /* 着色器自己写了 gl_PointSize */
                add(&b, "  %%rs%d.big = fadd float %%rs%d.g%d, 1.000000e+00\n", k, k, sized);
                add(&b, "  %%rs%d.s = insertvalue %s %s, float %%rs%d.big, %d\n", k, t.p, last, k, sized);
                snprintf(last, sizeof last, "%%rs%d.s", k);
            }
            if (stage == 'v' && line) {
                char where[24];
                snprintf(where, sizeof where, window ? "%%rs%d.u" : "%%rs%d.g%d", k, clipped);
                add(&b, "  %%rs%d.l = insertvalue %s %s, <4 x float> %s, %d\n", k, t.p, last, where, fields + point + !!clip);
                snprintf(last, sizeof last, "%%rs%d.l", k);
            }
            if (dash) {
                add(&b, "  %%rs%d.di = zext i32 %s to i64\n  %%rs%d.dp = getelementptr float, float addrspace(2)* %%refract_dashes, i64 %%rs%d.di\n"
                        "  %%rs%d.dv = load float, float addrspace(2)* %%rs%d.dp, align 4\n", k, vertex, k, k, k, k);
                add(&b, "  %%rs%d.dash = insertvalue %s %s, float %%rs%d.dv, %d\n", k, t.p, last, k, fields + point + !!clip + line);
                snprintf(last, sizeof last, "%%rs%d.dash", k);
            }
            add(&b, "  ret %s %s\n", t.p, last);
        }
        p = end + 1;
    }
    addn(&b, "}\n", 2);
    if ((alpha || (stage == 'f' && (round || dash || dots))) && !strstr(text, "@air.discard_fragment("))
        add(&b, "\ndeclare void @air.discard_fragment()\n");
    if (clip && !strstr(text, "@air.dot.v4f32("))
        add(&b, "\ndeclare float @air.dot.v4f32(<4 x float>, <4 x float>)\n");

    if (stage == 'f' && round && !strstr(text, "@air.dfdx.v2f32("))
        add(&b, "\ndeclare <2 x float> @air.dfdx.v2f32(<2 x float>)\n");
    if (stage == 'f' && round && !strstr(text, "@air.sqrt.f32("))
        add(&b, "\ndeclare float @air.sqrt.f32(float)\n");
    for (int i = 0; stage == 'f' && line && i < 2; i++) {
        char name[24];
        snprintf(name, sizeof name, "@air.dfd%c.v2f32(", "xy"[i]);
        if (!strstr(text, name))
            add(&b, "\ndeclare <2 x float> %s<2 x float>)\n", name);
    }

    if (stage == 'f' && dash && !strstr(text, "@air.convert.f.f32.u.i32("))
        add(&b, "\ndeclare float @air.convert.f.f32.u.i32(i32)\n");
    if (((stage == 'f' && dash) || dots) && !strstr(text, "@air.convert.u.i32.f.f32("))
        add(&b, "\ndeclare i32 @air.convert.u.i32.f.f32(float)\n");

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
        } else if ((point || clip || (stage == 'v' && (line || dash))) && !strncmp(p, out_key, (size_t)out_n)) {
            addn(&b, p, n - 1);
            if (point)
                add(&b, ", !900001");
            if (clip)
                add(&b, ", !900002");
            if (stage == 'v' && line)
                add(&b, ", !900008");
            if (stage == 'v' && dash)
                add(&b, ", !900012");
            add(&b, "}");
        } else if (added && !strncmp(p, in_key, (size_t)in_n)) {
            addn(&b, p, n - 1);
            addn(&b, list.p, list.n);
            add(&b, "}");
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
    if (stage == 'v' && line)
        add(&b, "!900008 = !{!\"air.vertex_output\", !\"user(refract_line)\", !\"air.arg_type_name\", !\"float4\"}\n");
    if (stage == 'v' && dash)
        add(&b, "!900012 = !{!\"air.vertex_output\", !\"user(refract_dash)\", !\"air.arg_type_name\", !\"float\"}\n");
    if (added)
        addn(&b, nodes.p, nodes.n);
    free(defs.p);
    free(list.p);
    free(nodes.p);
    free(t.p);
    free(a.p);
    return b.p;
}

/* 函数体里每个 air.dfdy 的参数取负，结果也就取负。没有 dfdy 时返回 NULL */
static char *negate_dfdy(const char *text)
{
    const char *def = strstr(text, "\ndefine {"), *stop = def ? strstr(def, "\n}") : NULL, *from = text;
    struct buf b = {0};
    int count = 0;
    for (const char *p = def; stop && (p = strstr(p, "@air.dfdy.")) && p < stop; p++) {
        const char *open = strchr(p, '('), *close = open ? strchr(open, ')') : NULL, *line = p, *value = close;
        if (!close || close > stop)
            break;
        while (line[-1] != '\n')
            line--;
        while (value > open && value[-1] != ' ')
            value--;                                          /* (类型 %值) */
        if (*value != '%')
            continue;
        addn(&b, from, (size_t)(line - from));
        add(&b, "  %%rsdy%d = fsub %.*s zeroinitializer, %.*s\n", count, (int)(value - 1 - open - 1), open + 1, (int)(close - value), value);
        addn(&b, line, (size_t)(value - line));
        add(&b, "%%rsdy%d", count++);
        from = close;
        p = close;
    }
    if (count)
        addn(&b, from, strlen(from));
    return b.p;
}

/* 画窗口时 Metal 的 y 朝下，与 GL 相反：程序用到的 gl_FragCoord 换成 %rsplace，由 add_state_to 在入口处用画面高度翻过来；
 * dFdy 的正负也反过来。画 FBO 时渲染器用负高度的 viewport，两边一致，列表里也没有高度这一项。 */
static char *add_state(const char *text, struct state st, char stage)
{
    int window = stage == 'f' && st.height_at >= 0, outputs, inputs, place = -1;
    char *turned = window ? negate_dfdy(text) : NULL;
    if (turned)
        text = turned;
    const char *sig = strstr(text, "* @__main, !");
    if (window && sig && sscanf(sig, "* @__main, !%d, !%d", &outputs, &inputs) == 2)
        place = argument(text, inputs, "\"air.position\"");
    char *renamed = place >= 0 ? rename_argument(text, place, "%rsplace") : NULL;
    char *full = renamed ? add_state_to(renamed, st, stage, 1) : NULL;
    free(renamed);
    if (!full)
        full = add_state_to(text, st, stage, 0);
    if (full)
        free(turned);
    return full ? full : turned;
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
