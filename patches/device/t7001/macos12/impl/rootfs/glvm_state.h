/* 把 pluginData（macOS 的 OpenGL 给函数变体带的状态）写进 AIR 文本：alpha test 与用户裁剪面。glvm_relay.c 包含，不单独编译。
 *
 * AppleMetalOpenGLRenderer 在 buildPipelineStateDescriptor 里填这份数据（偏移由反汇编得出，与 A8X 上记下的样本一致）：
 *              顶点（128 字节起）              片元（112 字节起）
 *   状态位     +8  u32（位 7：平滑着色）        +0  u32（位 7：平滑着色，位 11：双面）
 *   状态       +12 u8：启用的裁剪面掩码          +4  u16：alpha 比较函数（GL_NEVER…GL_ALWAYS）
 *   追加项数   +124 u16                        +108 u16
 *   程序常量   +126 u16：几个 vec4              +110 u16
 *   追加项     +128 u32[]                      +112 u32[]：低 4 位是种类，往上 16 位是字节偏移
 * 追加项说明渲染器在 uniform 缓冲（0 号）里、程序自己的常量之后又放了什么：1 = 启用的裁剪面方程（按编号从小到大，各 16 字节），
 * 3 = alpha 参考值（一个 float）；0 = glPointSize 的值，还没有用上。Apple Silicon 上由显卡驱动的编译器后端读这份数据；A8X 的后端来自 iPadOS，没有这一段。
 *
 * 做法：原入口改名为 refract_body，另写一个同名的入口调用它，再对返回值加工。只认得出的形状才改；认不出就返回 NULL，
 * 调用方照旧用没改过的模块（画面缺这项效果，与从前一样）。 */
#include <stdarg.h>

enum { STATE_CLIP_PLANES = 1, STATE_ALPHA_REF = 3 };
enum { MAX_ARGS = 64, MAX_EDITS = 16, MAX_PLANES = 6 };

typedef struct {
    int alpha;                                           /* GL 比较函数，0 = 没开 */
    unsigned alpha_at;                                   /* 参考值在 uniform 缓冲里的字节偏移 */
    unsigned planes, planes_at;                          /* 启用几个裁剪面，方程从哪里开始 */
} gl_state;

static unsigned read_u16(const unsigned char *p) { return (unsigned)p[0] | (unsigned)p[1] << 8; }

/* 从 pluginData 里取要处理的状态；都没开返回 0 */
static int read_state(const void *data, size_t size, int fragment, gl_state *state)
{
    const unsigned char *d = data;
    size_t head = fragment ? 112 : 128;

    memset(state, 0, sizeof *state);
    if (!d || size < head)
        return 0;
    size_t count = read_u16(d + head - 4), base = (size_t)read_u16(d + head - 2) * 16;
    for (size_t i = 0; i < count && head + 4 * i + 4 <= size; i++) {
        const unsigned char *item = d + head + 4 * i;
        uint32_t word = (uint32_t)item[0] | (uint32_t)item[1] << 8 | (uint32_t)item[2] << 16 | (uint32_t)item[3] << 24;
        unsigned at = (unsigned)base + (word >> 4 & 0xFFFF);
        if (fragment && (word & 15) == STATE_ALPHA_REF) {
            state->alpha = (int)read_u16(d + 4);
            state->alpha_at = at;
        } else if (!fragment && (word & 15) == STATE_CLIP_PLANES) {
            state->planes = (unsigned)__builtin_popcount(d[12] & ((1u << MAX_PLANES) - 1));
            state->planes_at = at;
        }
    }
    return state->alpha || state->planes;
}

typedef struct { const char *p; size_t n; } span;
typedef struct { char *s; size_t n, size; int failed; } text_buffer;
typedef struct { size_t at, cut; char *with; } edit;       /* 原文 [at, at + cut) 换成 with */

__attribute__((format(printf, 2, 3))) static void add(text_buffer *b, const char *format, ...)
{
    va_list args;
    if (b->failed)
        return;
    va_start(args, format);
    int n = vsnprintf(NULL, 0, format, args);
    va_end(args);
    if (n < 0) {
        b->failed = 1;
        return;
    }
    if (b->n + (size_t)n + 1 > b->size) {
        size_t size = (b->n + (size_t)n + 1) * 2;
        char *s = realloc(b->s, size);
        if (!s) {
            b->failed = 1;
            return;
        }
        b->s = s;
        b->size = size;
    }
    va_start(args, format);
    vsnprintf(b->s + b->n, b->size - b->n, format, args);
    va_end(args);
    b->n += (size_t)n;
}

#define SPAN(x) (int)(x).n, (x).p

/* 从左括号 open 起找配对的右括号；引号里的不算 */
static const char *closing(const char *open, const char *end)
{
    int depth = 0, quoted = 0;
    for (const char *p = open; p < end; p++) {
        if (*p == '"')
            quoted = !quoted;
        else if (!quoted && strchr("([{<", *p))
            depth++;
        else if (!quoted && strchr(")]}>", *p) && --depth == 0)
            return p;
    }
    return NULL;
}

/* 按最外层的逗号切开 [p, end)，去掉两头空格；返回个数，放不下返回 -1 */
static int split(const char *p, const char *end, span *items, int max)
{
    int n = 0;
    while (p < end && *p == ' ')
        p++;
    while (p < end) {
        const char *q = p;
        while (q < end && *q != ',') {
            const char *close = strchr("([{<", *q) ? closing(q, end) : NULL;
            if (*q == '"')
                close = memchr(q + 1, '"', (size_t)(end - q - 1));
            q = close ? close + 1 : q + 1;
        }
        if (n == max)
            return -1;
        items[n++] = (span){p, (size_t)(q - p)};
        p = q + 1;
        while (p < end && *p == ' ')
            p++;
    }
    for (int i = 0; i < n; i++)
        while (items[i].n && items[i].p[items[i].n - 1] == ' ')
            items[i].n--;
    return n;
}

/* 类型：第一个最外层空格之前，连同紧跟的 addrspace(N)* */
static span type_of(span item)
{
    const char *p = item.p, *end = p + item.n;
    while (p < end && *p != ' ') {
        const char *close = strchr("([{<", *p) ? closing(p, end) : NULL;
        p = close ? close + 1 : p + 1;
    }
    const char *space = eat(p, end, " addrspace(");
    if (space && (space = eat_number(space, end, NULL)) && (space = eat(space, end, ")")))
        for (p = space; p < end && *p == '*'; p++)
            ;
    return (span){item.p, (size_t)(p - item.p)};
}

static int same(span a, const char *b) { return a.n == strlen(b) && !memcmp(a.p, b, a.n); }

/* 行首是 start 的那一行（start 自带行首的内容，不含换行） */
static span line_of(const char *text, const char *start)
{
    size_t n = strlen(start);
    for (const char *p = text; p; p = strchr(p, '\n') ? strchr(p, '\n') + 1 : NULL)
        if (!strncmp(p, start, n))
            return (span){p, strcspn(p, "\n")};
    return (span){NULL, 0};
}

static span node_of(const char *text, long id)
{
    char start[32];
    snprintf(start, sizeof start, "!%ld = ", id);
    return line_of(text, start);
}

/* 节点 !N = !{…} 的各项 */
static int items_of(span node, span *items, int max)
{
    const char *open = node.p ? memmem(node.p, node.n, "!{", 2) : NULL;
    return open && node.p[node.n - 1] == '}' ? split(open + 2, node.p + node.n - 1, items, max) : -1;
}

/* 项是 !N 时返回 N，否则 -1 */
static long id_of(span item)
{
    long id;
    const char *end = item.p + item.n, *p = eat(item.p, end, "!");
    return p && eat_number(p, end, &id) == end ? id : -1;
}

static int has(const span *items, int n, const char *name)
{
    char quoted[64];
    snprintf(quoted, sizeof quoted, "!\"%s\"", name);
    for (int i = 0; i < n; i++)
        if (same(items[i], quoted))
            return i;
    return -1;
}

/* 名字后面那一项是 i32 数字 */
static int number_after(const span *items, int n, const char *name, long *value, span *where)
{
    int i = has(items, n, name);
    if (i < 0 || i + 1 >= n)
        return 0;
    const char *end = items[i + 1].p + items[i + 1].n, *p = eat(items[i + 1].p, end, "i32 ");
    if (!p || eat_number(p, end, value) != end)
        return 0;
    if (where)
        *where = (span){p, (size_t)(end - p)};
    return 1;
}

typedef struct {
    const char *text;
    span name;                                             /* 入口名，连同前面的空格和 @：固定管线是 @vertexShader / @fragmentShader，GLSL 是 @__main */
    span define, ret, tail, function, outputs, inputs;     /* 定义行、返回类型、参数表之后到 { 之前、函数节点、两个列表节点 */
    span args[MAX_ARGS], elements[MAX_ARGS], out[MAX_ARGS], in[MAX_ARGS];
    int arg_count, element_count, out_count, in_count;     /* element_count 为 0：返回值不是结构 */
    char open[3], close[3];                                /* 返回结构的括号 */
    long next;                                             /* 可用的元数据编号 */
    edit edits[MAX_EDITS];
    int edit_count;
} module_text;

static int parse_module(module_text *m, const char *text, int fragment)
{
    span items[MAX_ARGS];
    long id;
    memset(m, 0, sizeof *m);
    m->text = text;
    span root = line_of(text, fragment ? "!air.fragment = " : "!air.vertex = ");
    if (items_of(root, items, MAX_ARGS) != 1 || (id = id_of(items[0])) < 0)
        return 0;
    m->function = node_of(text, id);
    int n = items_of(m->function, items, MAX_ARGS);
    if (n < 3 || id_of(items[1]) < 0 || id_of(items[2]) < 0)
        return 0;
    for (size_t k = items[0].n; k-- > 1 && !m->name.p;)
        if (items[0].p[k] == '@' && items[0].p[k - 1] == ' ')
            m->name = (span){items[0].p + k - 1, items[0].n - k + 1};
    if (!m->name.p)
        return 0;
    const char *name = NULL;
    for (const char *p = text; !name && (p = strstr(p, "define ")); p += 7) {
        size_t length = strcspn(p, "\n");
        name = p == text || p[-1] == '\n' ? memmem(p, length, m->name.p, m->name.n) : NULL;
        if (name && name[m->name.n] == '(')
            m->define = (span){p, length};
        else
            name = NULL;
    }
    if (!name || m->define.p[m->define.n - 1] != '{')
        return 0;
    const char *end = m->define.p + m->define.n, *open = name + m->name.n;
    const char *ret = m->define.p + 7;
    while (ret < name && !strchr("<{[", *ret)) {            /* 跳过 dso_local 之类；返回类型是向量或结构 */
        ret += strcspn(ret, " ");
        ret += *ret == ' ';
    }
    const char *close = ret < name ? closing(open, end) : NULL;
    if (!close)
        return 0;
    m->ret = (span){ret, (size_t)(name - ret)};
    m->tail = (span){close + 1, (size_t)(end - 1 - close - 1)};
    m->arg_count = split(open + 1, close, m->args, MAX_ARGS);
    int bracket = m->ret.p[0] == '{' ? 1 : m->ret.n > 1 && m->ret.p[0] == '<' && m->ret.p[1] == '{' ? 2 : 0;
    if (bracket) {
        memcpy(m->open, m->ret.p, (size_t)bracket);
        memcpy(m->close, m->ret.p + m->ret.n - bracket, (size_t)bracket);
        m->element_count = split(m->ret.p + bracket, m->ret.p + m->ret.n - bracket, m->elements, MAX_ARGS);
    }

    m->outputs = node_of(text, id_of(items[1]));
    m->inputs = node_of(text, id_of(items[2]));
    m->out_count = items_of(m->outputs, m->out, MAX_ARGS);
    m->in_count = items_of(m->inputs, m->in, MAX_ARGS);
    for (const char *p = text; p; p = strchr(p, '\n') ? strchr(p, '\n') + 1 : NULL)
        if (*p == '!' && eat_number(p + 1, p + strlen(p), &id) && id >= m->next)
            m->next = id + 1;
    return m->arg_count >= 0 && m->arg_count < MAX_ARGS && m->element_count >= 0 && m->element_count < MAX_ARGS && m->in_count == m->arg_count &&
           m->out_count == (m->element_count ? m->element_count : 1);
}

static void replace(module_text *m, const char *at, size_t cut, char *with)
{
    if (m->edit_count < MAX_EDITS)
        m->edits[m->edit_count] = (edit){(size_t)(at - m->text), cut, with};
    m->edit_count++;
}

/* 0 号缓冲（uniform；固定管线插件标的是 air.default_uniform，没有位置号）：有就取它是第几个参数，并把声明的大小放宽到 need 字节；没有返回 arg_count（由调用方补一个） */
static int uniform_argument(module_text *m, unsigned need)
{
    for (int i = 0; i < m->in_count; i++) {
        span items[MAX_ARGS], where;
        long index, size;
        int n = items_of(node_of(m->text, id_of(m->in[i])), items, MAX_ARGS);
        if (n < 2 || (has(items, n, "air.default_uniform") != 1 &&
                      (has(items, n, "air.buffer") != 1 || !number_after(items, n, "air.location_index", &index, NULL) || index)))
            continue;
        const char *end = items[0].p + items[0].n, *p = eat(items[0].p, end, "i32 ");
        long argument;
        if (!p || eat_number(p, end, &argument) != end || argument >= m->arg_count)
            return -1;
        if (number_after(items, n, "air.buffer_size", &size, &where) && size < (long)need) {
            text_buffer b = {0};
            add(&b, "%u", need);
            replace(m, where.p, where.n, b.s);
        }
        return (int)argument;
    }
    return m->arg_count;
}

/* 新入口开头：声明、调用原入口（结果 %r）、uniform 缓冲转成 float 指针 %u */
static int open_wrapper(module_text *m, text_buffer *b, const char *ret, int uniform, unsigned need, char stage)
{
    static const char ADDED[] = "<4 x float> addrspace(2)*";
    int added = uniform == m->arg_count;
    span type = added ? (span){ADDED, sizeof ADDED - 1} : type_of(m->args[uniform]);
    if (type.n < 2 || type.p[type.n - 1] != '*' || !memmem(type.p, type.n, "addrspace(2)", 12))
        return 0;

    add(b, "define %s%.*s(", ret, SPAN(m->name));
    for (int i = 0; i < m->arg_count; i++) {
        /* 去掉原来的参数名，属性留着；这里统一叫 %a0、%a1… */
        size_t n = m->args[i].n;
        const char *name = NULL;
        for (size_t k = n; k-- > 0 && m->args[i].p[k] != ' ';)
            if (m->args[i].p[k] == '%' && k && m->args[i].p[k - 1] == ' ')
                name = m->args[i].p + k;
        add(b, "%s%.*s %%a%d", i ? ", " : "", name ? (int)(name - m->args[i].p - 1) : (int)n, m->args[i].p, i);
    }
    if (added)
        add(b, "%s%s noalias nocapture readonly \"air-buffer-no-alias\" %%a%d", m->arg_count ? ", " : "", ADDED, uniform);
    add(b, ")%.*s{\n  %%r = call %.*s @refract_body(", SPAN(m->tail), SPAN(m->ret));
    for (int i = 0; i < m->arg_count; i++)
        add(b, "%s%.*s %%a%d", i ? ", " : "", SPAN(type_of(m->args[i])), i);
    add(b, ")\n  %%u = bitcast %.*s %%a%d to float addrspace(2)*\n", SPAN(type), uniform);

    /* 原入口改名、改成内部函数 */
    text_buffer define = {0};
    const char *args = (const char *)memmem(m->define.p, m->define.n, m->name.p, m->name.n) + m->name.n + 1;
    add(&define, "define internal %.*s @refract_body(%.*s)%.*salwaysinline {", SPAN(m->ret), (int)(m->tail.p - 1 - args), args, SPAN(m->tail));
    replace(m, m->define.p, m->define.n, define.s);

    /* 函数节点里的类型；补上的参数在输入列表末尾登记 */
    text_buffer signature = {0};
    const char *old = (const char *)memmem(m->function.p, m->function.n, "!{", 2) + 2;
    add(&signature, "%s (", ret);
    for (int i = 0; i < m->arg_count; i++)
        add(&signature, "%s%.*s", i ? ", " : "", SPAN(type_of(m->args[i])));
    if (added)
        add(&signature, "%s%s", m->arg_count ? ", " : "", ADDED);
    add(&signature, ")*");
    replace(m, old, (size_t)(m->name.p - old), signature.s);
    int failed = define.failed || signature.failed;
    if (added) {
        text_buffer list = {0}, node = {0};
        add(&list, "%s!%ld", m->in_count ? ", " : "", m->next);
        replace(m, m->inputs.p + m->inputs.n - 1, 0, list.s);
        add(&node, "\n!%ld = !{i32 %d, !\"air.buffer\", !\"air.buffer_size\", i32 %u, !\"air.location_index\", i32 0, i32 1, !\"air.read\", "
            "!\"air.arg_type_size\", i32 16, !\"air.arg_type_align_size\", i32 16, !\"air.arg_type_name\", !\"float4\", "
            "!\"air.arg_name\", !\"%cs_uniform_buffer\"}", m->next++, uniform, need, stage);
        replace(m, m->inputs.p + m->inputs.n, 0, node.s);
        failed |= list.failed || node.failed;
    }
    return !failed;
}

static void load_uniform(text_buffer *b, const char *name, unsigned at)
{
    add(b, "  %%%s.p = getelementptr inbounds float, float addrspace(2)* %%u, i64 %u\n"
        "  %%%s = load float, float addrspace(2)* %%%s.p, align 4\n", name, at / 4, name, name);
}

/* alpha test：0 号颜色输出的 alpha 与参考值比较，不过就丢弃片元。
 * alpha 先收进 0–1：渲染目标是定点格式时 GL 比较的是收过的值（参考值渲染器已经收过）；浮点目标上大于 1 的 alpha 会与 GL 不同。 */
static int add_alpha_test(module_text *m, text_buffer *b, const gl_state *state)
{
    static const char *const PASS[] = {"false", "olt", "oeq", "ole", "ogt", "une", "oge", "true"};    /* 0x200 GL_NEVER 起 */
    int color = -1;
    char ret[1024];
    unsigned need = state->alpha_at + 4;

    if (state->alpha < 0x200 || state->alpha > 0x207 || m->ret.n >= sizeof ret)
        return 0;
    for (int i = 0; i < m->out_count && color < 0; i++) {
        span items[MAX_ARGS];
        long target;
        int n = items_of(node_of(m->text, id_of(m->out[i])), items, MAX_ARGS);
        if (n > 1 && number_after(items, n, "air.render_target", &target, NULL) && target == 0)
            color = i;
    }
    if (color < 0)
        return 0;
    span type = m->element_count ? m->elements[color] : m->ret;
    int half = same(type, "<4 x half>");
    if (!half && !same(type, "<4 x float>"))
        return 0;
    int uniform = uniform_argument(m, need);
    snprintf(ret, sizeof ret, "%.*s", SPAN(m->ret));
    if (uniform < 0 || !open_wrapper(m, b, ret, uniform, need, 'f'))
        return 0;
    if (m->element_count)
        add(b, "  %%c = extractvalue %s %%r, %d\n", ret, color);
    add(b, "  %%x = extractelement %.*s %s, i32 3\n", SPAN(type), m->element_count ? "%c" : "%r");
    add(b, half ? "  %%w = fpext half %%x to float\n" : "  %%w = fadd float %%x, 0.0\n");
    load_uniform(b, "ref", state->alpha_at);
    add(b, "  %%low = fcmp olt float %%w, 0.0\n  %%w0 = select i1 %%low, float 0.0, float %%w\n"
        "  %%high = fcmp ogt float %%w0, 1.0\n  %%alpha = select i1 %%high, float 1.0, float %%w0\n"
        "  %%pass = fcmp %s float %%alpha, %%ref\n  br i1 %%pass, label %%keep, label %%kill\n\n"
        "kill:\n  call void @air.discard_fragment()\n  br label %%keep\n\nkeep:\n  ret %s %%r\n}\n", PASS[state->alpha - 0x200], ret);
    if (!strstr(m->text, "\ndeclare void @air.discard_fragment("))
        add(b, "\ndeclare void @air.discard_fragment()\n");
    return 1;
}

/* 用户裁剪面：到每个启用平面的距离写进 clip_distance。被裁的点取插件给的 clip_vertex 输出（写完就去掉，后端不用它）；
 * 没有就用裁剪空间位置。着色器自己写了 clip_distance 的不动。 */
static int add_clip_planes(module_text *m, text_buffer *b, const gl_state *state)
{
    int position = -1, vertex = -1;
    unsigned need = state->planes_at + 16 * state->planes;
    text_buffer ret = {0}, list = {0}, node = {0};

    for (int i = 0; i < m->out_count; i++) {
        span items[MAX_ARGS];
        int n = items_of(node_of(m->text, id_of(m->out[i])), items, MAX_ARGS);
        if (n < 1 || has(items, n, "air.clip_distance") >= 0)
            return 0;
        if (has(items, n, "air.position") == 0)
            position = i;
        else if (has(items, n, "air.clip_vertex") == 0)
            vertex = i;
    }
    int from = vertex >= 0 ? vertex : position;
    if (from < 0 || !same(m->element_count ? m->elements[from] : m->ret, "<4 x float>"))
        return 0;
    int uniform = uniform_argument(m, need);
    add(&ret, "%s ", m->element_count ? m->open : "<{");
    for (int i = 0; i < m->out_count; i++)
        if (i != vertex)
            add(&ret, "%.*s, ", SPAN(m->element_count ? m->elements[i] : m->ret));
    add(&ret, "[%u x float] %s", state->planes, m->element_count ? m->close : "}>");
    if (uniform < 0 || ret.failed || !open_wrapper(m, b, ret.s, uniform, need, 'v')) {
        free(ret.s);
        return 0;
    }

    if (m->element_count)
        add(b, "  %%v = extractvalue %.*s %%r, %d\n", SPAN(m->ret), from);
    for (int k = 0; k < 4; k++)
        add(b, "  %%v%d = extractelement <4 x float> %s, i32 %d\n", k, m->element_count ? "%v" : "%r", k);
    add(b, "  %%o0 = insertvalue %s undef, float 0.0, %d, 0\n", ret.s, m->out_count - (vertex >= 0));
    int last = 0, slot = 0;
    for (int i = 0; i < m->out_count; i++) {
        span type = m->element_count ? m->elements[i] : m->ret;
        if (i == vertex)
            continue;
        if (m->element_count)
            add(b, "  %%e%d = extractvalue %.*s %%r, %d\n", i, SPAN(m->ret), i);
        char value[16] = "%r";
        if (m->element_count)
            snprintf(value, sizeof value, "%%e%d", i);
        add(b, "  %%o%d = insertvalue %s %%o%d, %.*s %s, %d\n", last + 1, ret.s, last, SPAN(type), value, slot++);
        last++;
    }
    for (unsigned plane = 0; plane < state->planes; plane++) {
        char name[16];
        for (unsigned k = 0; k < 4; k++) {
            snprintf(name, sizeof name, "p%u.%u", plane, k);
            load_uniform(b, name, state->planes_at + 16 * plane + 4 * k);
            add(b, "  %%m%u.%u = fmul float %%v%u, %%%s\n", plane, k, k, name);
            if (k)
                add(b, "  %%s%u.%u = fadd float %%%s%u.%u, %%m%u.%u\n", plane, k, k > 1 ? "s" : "m", plane, k - 1, plane, k);
        }
        add(b, "  %%o%d = insertvalue %s %%o%d, float %%s%u.3, %d, %u\n", last + 1, ret.s, last, plane, slot, plane);
        last++;
    }
    add(b, "  ret %s %%o%d\n}\n", ret.s, last);

    for (int i = 0; i < m->out_count; i++)
        if (i != vertex)
            add(&list, "%.*s, ", SPAN(m->out[i]));
    add(&list, "!%ld}", m->next);
    const char *open = (const char *)memmem(m->outputs.p, m->outputs.n, "!{", 2) + 2;
    replace(m, open, (size_t)(m->outputs.p + m->outputs.n - open), list.s);
    add(&node, "\n!%ld = !{!\"air.clip_distance\", !\"air.clip_distance_array_size\", i32 %u, !\"air.arg_type_name\", !\"float\", "
        "!\"air.arg_name\", !\"refract_clip\"}", m->next++, state->planes);
    replace(m, m->outputs.p + m->outputs.n, 0, node.s);
    int failed = list.failed || node.failed;
    free(ret.s);
    return !failed;
}

static int by_position(const void *a, const void *b)
{
    const edit *x = a, *y = b;
    return x->at < y->at ? -1 : x->at > y->at;
}

/* 返回改好的模块文本（调用方释放）；不需要或做不到返回 NULL */
static char *lower_state(const char *text, const gl_state *state, int fragment)
{
    module_text *m = malloc(sizeof *m);
    text_buffer wrapper = {0}, out = {0};
    int ok = 0;

    if (m && parse_module(m, text, fragment)) {
        ok = fragment ? add_alpha_test(m, &wrapper, state) : add_clip_planes(m, &wrapper, state);
        ok = ok && !wrapper.failed && m->edit_count <= MAX_EDITS;
        for (int i = 0; i < m->edit_count && i < MAX_EDITS; i++)
            ok = ok && m->edits[i].with;
    }
    if (ok) {
        size_t at = 0;
        /* 新入口放在原入口前面；同一位置的几处按加入的先后 */
        mergesort(m->edits, (size_t)m->edit_count, sizeof *m->edits, by_position);
        for (int i = 0; i < m->edit_count; i++) {
            add(&out, "%.*s", (int)(m->edits[i].at - at), text + at);
            if (text + m->edits[i].at == m->define.p)
                add(&out, "%s\n", wrapper.s);
            add(&out, "%s", m->edits[i].with);
            at = m->edits[i].at + m->edits[i].cut;
        }
        add(&out, "%s", text + at);
    }
    for (int i = 0; m && i < m->edit_count && i < MAX_EDITS; i++)
        free(m->edits[i].with);
    free(wrapper.s);
    free(m);
    if (!ok || out.failed) {
        free(out.s);
        return NULL;
    }
    return out.s;
}
