/* 着色器自己读 [[instance_id]] / [[vertex_id]] 时的 baseInstance / baseVertex。由 agx_base_draw.c 直接 #include。
 *
 * 平移缓冲偏移只对 stage_in 的属性有效；着色器里的编号应当包含 base，A8X 的硬件不加。用源码编译着色器的程序
 * （wgpu、MoltenVK、Dawn、ANGLE）可以在编译前改源码：给读编号的顶点函数加一个常量缓冲参数，函数开头把 base 加上：
 *     vertex V f(uint i [[instance_id]]) { … }
 *  -> vertex V f(uint refract_in_i [[instance_id]], constant unsigned *refract_base_22 [[buffer(22)]])
 *     { auto i = decltype(refract_in_i)(refract_in_i + refract_base_22[1]); … }
 * 参数名留在位码里，建管线时靠它认出改过的函数和用的槽。槽从 22 往下找源码里没出现过的：程序的常量缓冲一般从 0 往上放，
 * 顶点缓冲从 30 往下放。看不懂的写法（宏拼出来的函数头、buffer(常量名)）不改，改后编译不过就用原来的源码。
 * 全部插在原来的行里，行号不变。
 *
 * 限制：预先编译好的 metallib 改不了；管线的顶点缓冲正好也放在这个槽时画面会错；用 setVertexBytes 放进这个槽、给之后另一条管线
 * 用的内容会丢（槽都在 16–22，没见过这样的程序）。 */
#include <ctype.h>

enum { VB_BASE_HIGH = 22, VB_BASE_LOW = 16 };
#define VB_BASE_NAME "refract_base_"

typedef struct { const char *at; size_t length; } vb_token;

/* 下一个记号：标识符/数字整个返回，其他一个字符；跳过空白、注释、预处理行、字符串。读完返回 0。 */
static int vb_next(const char **cursor, vb_token *token)
{
    const char *p = *cursor;
    for (;;) {
        if (isspace((unsigned char)*p))
            p++;
        else if (p[0] == '/' && p[1] == '/')
            p += strcspn(p, "\n");
        else if (p[0] == '/' && p[1] == '*') {
            const char *end = strstr(p + 2, "*/");
            p = end ? end + 2 : p + strlen(p);
        } else if (*p == '#') {
            while (*p && *p != '\n')
                p += *p == '\\' && p[1] ? 2 : 1;
        } else if (*p == '"' || *p == '\'') {
            char quote = *p++;
            while (*p && *p != quote)
                p += *p == '\\' && p[1] ? 2 : 1;
            p += *p != 0;
        } else
            break;
    }
    token->at = p;
    while (isalnum((unsigned char)*p) || *p == '_')
        p++;
    token->length = p == token->at && *p ? (size_t)(++p - token->at) : (size_t)(p - token->at);
    *cursor = p;
    return token->length != 0;
}

static int vb_is(const vb_token *token, const char *text)
{
    return token->length == strlen(text) && !memcmp(token->at, text, token->length);
}

/* 源码里没用到的槽；没有或看不出来时返回 0 */
static unsigned vb_free_slot(const char *source)
{
    uint32_t used = 0;
    vb_token t;
    while (vb_next(&source, &t)) {
        if (!vb_is(&t, "buffer"))
            continue;
        const char *ahead = source;
        if (!vb_next(&ahead, &t) || !vb_is(&t, "(") || !vb_next(&ahead, &t))
            continue;
        if (!isdigit((unsigned char)*t.at))
            return 0;
        unsigned long slot = strtoul(t.at, 0, 0);
        if (slot < 32)
            used |= 1u << slot;
    }
    for (unsigned slot = VB_BASE_HIGH; slot >= VB_BASE_LOW; slot--)
        if (!(used >> slot & 1))
            return slot;
    return 0;
}

typedef struct { char *text; size_t length, room; int failed; } vb_text;

static void vb_append(vb_text *out, const char *bytes, size_t length)
{
    if (out->failed || out->length + length + 1 > out->room) {
        size_t room = (out->length + length + 1) * 2;
        char *text = out->failed ? 0 : realloc(out->text, room);
        if (!text) {
            out->failed = 1;
            return;
        }
        out->text = text;
        out->room = room;
    }
    memcpy(out->text + out->length, bytes, length);
    out->text[out->length += length] = 0;
}

static void vb_puts(vb_text *out, const char *text) { vb_append(out, text, strlen(text)); }

/* 改好的源码（malloc）；没有要改的返回 0 */
static char *vb_rewrite(const char *source)
{
    enum { MAX_IDS = 4 };
    vb_text out = {0};
    const char *cursor = source, *copied = source;
    char base[32] = "", argument[96];
    vb_token t;
    if (strstr(source, VB_BASE_NAME) || (!strstr(source, "instance_id") && !strstr(source, "vertex_id")))
        return 0;
    while (vb_next(&cursor, &t)) {
        if (!vb_is(&t, "vertex"))
            continue;
        /* 找参数表：vertex 之后第一个括号，中间不能有 ; { } */
        const char *p = cursor;
        int found = 0;
        while (!found && vb_next(&p, &t) && !vb_is(&t, ";") && !vb_is(&t, "{") && !vb_is(&t, "}"))
            found = vb_is(&t, "(");
        if (!found)
            continue;
        struct { vb_token name; int instance; } ids[MAX_IDS];
        unsigned count = 0, depth = 1, whole = 1;
        vb_token last[4] = {{0}};                               /* 前四个记号：名字 [ [ 编号 */
        while (depth && vb_next(&p, &t)) {
            depth += vb_is(&t, "(");
            depth -= vb_is(&t, ")");
            if (vb_is(&t, "base_instance") || vb_is(&t, "base_vertex"))
                whole = 0;
            int instance = vb_is(&last[3], "instance_id");
            if (vb_is(&t, "]") && (instance || vb_is(&last[3], "vertex_id"))) {
                char c = last[0].length ? *last[0].at : 0;
                if (count == MAX_IDS || !vb_is(&last[1], "[") || !vb_is(&last[2], "[") || !(isalpha((unsigned char)c) || c == '_'))
                    whole = 0;
                else {
                    ids[count].name = last[0];
                    ids[count++].instance = instance;
                }
            }
            memmove(last, last + 1, sizeof last - sizeof *last);
            last[3] = t;
        }
        const char *close = t.at;
        if (depth || !whole || !count || !vb_next(&p, &t) || !vb_is(&t, "{"))
            continue;
        if (!*base) {
            unsigned slot = vb_free_slot(source);
            if (!slot)
                return 0;
            snprintf(base, sizeof base, VB_BASE_NAME "%u", slot);
            snprintf(argument, sizeof argument, ", constant unsigned *%s [[buffer(%u)]]", base, slot);
        }
        for (unsigned i = 0; i < count; i++) {
            vb_append(&out, copied, (size_t)(ids[i].name.at - copied));
            vb_puts(&out, "refract_in_");
            copied = ids[i].name.at;
        }
        vb_append(&out, copied, (size_t)(close - copied));
        vb_puts(&out, argument);
        vb_append(&out, close, (size_t)(p - close));
        for (unsigned i = 0; i < count; i++) {
            vb_puts(&out, " auto ");
            vb_append(&out, ids[i].name.at, ids[i].name.length);
            vb_puts(&out, " = decltype(refract_in_");
            vb_append(&out, ids[i].name.at, ids[i].name.length);
            vb_puts(&out, ")(refract_in_");
            vb_append(&out, ids[i].name.at, ids[i].name.length);
            vb_puts(&out, " + ");
            vb_puts(&out, base);
            vb_puts(&out, ids[i].instance ? "[1]);" : "[0]);");
        }
        copied = cursor = p;
    }
    if (copied != source)
        vb_puts(&out, copied);
    if (out.failed || !out.text) {
        free(out.text);
        return 0;
    }
    return out.text;
}
