/* OpenGL 自检：同一画面分别用软件渲染和 GPU 各画一遍，读回像素逐点比较。用法见 usage()，编译见 build.sh。
 *
 * OpenGL 走 GPU 时按着色器来源分几条路（glvm_relay.c）：GLSL 由 macOS 生成 IR，固定管线与 ARB 程序由 GL 插件生成，
 * uniform 又按名字绑定。一条路坏了，画面可能是空白、错色，也可能让 GPU 报 lockup。每个用例只碰其中一两条，好定位。
 *
 * 每个用例 × 每种渲染各起一个子进程：GPU 出错时内核只拉黑那个进程。
 * 都画到离屏 FBO，不需要窗口。画布宽高取质数，读回时顺带走到 agx_shim.c 里 dispatchThreads 的退化分支。
 */
#define GL_SILENCE_DEPRECATION 1
#include <CoreFoundation/CoreFoundation.h>
#include <IOSurface/IOSurface.h>
#include <OpenGL/CGLIOSurface.h>
#include <OpenGL/OpenGL.h>
#include <OpenGL/gl.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <math.h>
#include <signal.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

enum { W = 241, H = 251, CHANNEL_TOLERANCE = 12, CHILD_TIMEOUT = 60 };
#define MAGIC 0x54534c47u

/* 子进程交给父进程的结果；没有这个文件就是子进程中途死了 */
struct result {
    uint32_t magic, ok;
    char renderer[128];
    char message[1024];
    unsigned char pixels[W * H * 4];
};

void trace_install(void);                                      /* trace.m */

static struct result out;
static const char *out_path;
static CGLContextObj context;

/* --- 扩展与 3.x 函数：gl.h 与 gl3.h 不宜混用，按名字取 --- */
#define FUNCTIONS(F) \
    F(void, glGenFramebuffers, (GLsizei, GLuint *)) \
    F(void, glBindFramebuffer, (GLenum, GLuint)) \
    F(void, glFramebufferTexture2D, (GLenum, GLenum, GLenum, GLuint, GLint)) \
    F(void, glFramebufferRenderbuffer, (GLenum, GLenum, GLenum, GLuint)) \
    F(GLenum, glCheckFramebufferStatus, (GLenum)) \
    F(void, glGenRenderbuffers, (GLsizei, GLuint *)) \
    F(void, glBindRenderbuffer, (GLenum, GLuint)) \
    F(void, glRenderbufferStorage, (GLenum, GLenum, GLsizei, GLsizei)) \
    F(void, glRenderbufferStorageMultisample, (GLenum, GLsizei, GLenum, GLsizei, GLsizei)) \
    F(void, glBlitFramebuffer, (GLint, GLint, GLint, GLint, GLint, GLint, GLint, GLint, GLbitfield, GLenum)) \
    F(void, glGenerateMipmap, (GLenum)) \
    F(void, glGenVertexArrays, (GLsizei, GLuint *)) \
    F(void, glBindVertexArray, (GLuint)) \
    F(GLuint, glGetUniformBlockIndex, (GLuint, const GLchar *)) \
    F(void, glUniformBlockBinding, (GLuint, GLuint, GLuint)) \
    F(void, glBindBufferBase, (GLenum, GLuint, GLuint)) \
    F(void, glDrawElementsBaseVertex, (GLenum, GLsizei, GLenum, const void *, GLint)) \
    F(void, glDrawArraysInstanced, (GLenum, GLint, GLsizei, GLsizei)) \
    F(void, glGenProgramsARB, (GLsizei, GLuint *)) \
    F(void, glBindProgramARB, (GLenum, GLuint)) \
    F(void, glProgramStringARB, (GLenum, GLenum, GLsizei, const void *)) \
    F(void, glProgramLocalParameter4fARB, (GLenum, GLuint, GLfloat, GLfloat, GLfloat, GLfloat)) \
    F(void, glProgramEnvParameter4fARB, (GLenum, GLuint, GLfloat, GLfloat, GLfloat, GLfloat))
#define DECLARE(ret, name, args) static ret (*p_##name) args;
FUNCTIONS(DECLARE)

enum {
    FRAMEBUFFER = 0x8D40, READ_FRAMEBUFFER = 0x8CA8, DRAW_FRAMEBUFFER = 0x8CA9, RENDERBUFFER = 0x8D41,
    COLOR0 = 0x8CE0, DEPTH_ATTACHMENT = 0x8D00, FRAMEBUFFER_OK = 0x8CD5, DEPTH24 = 0x81A6, DEPTH24_STENCIL8 = 0x88F0, STENCIL_ATTACHMENT = 0x8D20,
    UNIFORM_BUFFER = 0x8A11, VERTEX_ARB = 0x8620, FRAGMENT_ARB = 0x8804, ASCII_ARB = 0x8875,
    ERROR_POSITION_ARB = 0x864B, ERROR_STRING_ARB = 0x8874, RECTANGLE = 0x84F5, FORMAT_RG = 0x8227,
    BGRA_REV_TYPE = 0x8367
};

static void finish(int ok)
{
    char partial[PATH_MAX];
    FILE *f;

    out.magic = MAGIC;
    out.ok = (uint32_t)ok;
    snprintf(partial, sizeof partial, "%s.part", out_path);
    f = fopen(partial, "wb");
    if (!f || fwrite(&out, sizeof out, 1, f) != 1 || fclose(f) != 0 || rename(partial, out_path) != 0)
        _exit(4);
    _exit(ok ? 0 : 3);
}

__attribute__((noreturn, format(printf, 1, 2))) static void fail(const char *format, ...)
{
    va_list args;
    va_start(args, format);
    vsnprintf(out.message, sizeof out.message, format, args);
    va_end(args);
    finish(0);
    _exit(4);                                                /* 到不了：finish 不返回 */
}

static void check(const char *where)
{
    GLenum error = glGetError();
    if (error)
        fail("%s：GL 错误 0x%04x", where, error);
}

/* --- 公用小件 --- */
static GLuint canvas, canvas_texture;

static GLuint make_texture(int w, int h, GLint internal, GLenum format, GLenum type, const void *data, GLint filter)
{
    GLuint texture;
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, filter);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, filter);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glTexImage2D(GL_TEXTURE_2D, 0, internal, w, h, 0, format, type, data);
    return texture;
}

/* 平滑渐变叠大方格；内容足够低频，过滤精度的差别不会超出容差 */
static GLuint pattern(int w, int h, int flavor)
{
    unsigned char *data = malloc((size_t)w * (size_t)h * 4);
    GLuint texture;
    if (!data)
        fail("内存不足");
    for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) {
            unsigned char *p = data + (y * w + x) * 4;
            int cell = (x * 4 / w + y * 4 / h + flavor) & 1;
            p[0] = (unsigned char)(x * 255 / (w - 1));
            p[1] = (unsigned char)(y * 255 / (h - 1));
            p[2] = cell ? 220 : 60;
            p[3] = (unsigned char)(flavor == 2 ? x * 255 / (w - 1) : 255);
        }
    texture = make_texture(w, h, GL_RGBA8, GL_RGBA, GL_UNSIGNED_BYTE, data, GL_LINEAR);
    free(data);
    return texture;
}

static GLuint framebuffer_for(GLuint texture, int w, int h, int depth)
{
    GLuint fbo, buffer;
    GLenum status;
    p_glGenFramebuffers(1, &fbo);
    p_glBindFramebuffer(FRAMEBUFFER, fbo);
    p_glFramebufferTexture2D(FRAMEBUFFER, COLOR0, GL_TEXTURE_2D, texture, 0);
    if (depth) {
        p_glGenRenderbuffers(1, &buffer);
        p_glBindRenderbuffer(RENDERBUFFER, buffer);
        p_glRenderbufferStorage(RENDERBUFFER, DEPTH24, w, h);
        p_glFramebufferRenderbuffer(FRAMEBUFFER, DEPTH_ATTACHMENT, RENDERBUFFER, buffer);
    }
    status = p_glCheckFramebufferStatus(FRAMEBUFFER);
    if (status != FRAMEBUFFER_OK)
        fail("FBO 不完整：0x%04x", status);
    return fbo;
}

static GLuint shader(GLenum kind, const char *source)
{
    GLuint s = glCreateShader(kind);
    GLint good = 0;
    char log[800] = "";
    glShaderSource(s, 1, &source, NULL);
    glCompileShader(s);
    glGetShaderiv(s, GL_COMPILE_STATUS, &good);
    if (!good) {
        glGetShaderInfoLog(s, sizeof log, NULL, log);
        fail("着色器编译失败：%s", log);
    }
    return s;
}

static GLuint program(const char *vertex, const char *fragment)
{
    GLuint p = glCreateProgram();
    GLint good = 0;
    char log[800] = "";
    glAttachShader(p, shader(GL_VERTEX_SHADER, vertex));
    glAttachShader(p, shader(GL_FRAGMENT_SHADER, fragment));
    glLinkProgram(p);
    glGetProgramiv(p, GL_LINK_STATUS, &good);
    if (!good) {
        glGetProgramInfoLog(p, sizeof log, NULL, log);
        fail("程序链接失败：%s", log);
    }
    return p;
}

static GLuint buffer(GLenum target, const void *data, size_t size)
{
    GLuint b;
    glGenBuffers(1, &b);
    glBindBuffer(target, b);
    glBufferData(target, (GLsizeiptr)size, data, GL_STATIC_DRAW);
    return b;
}

static void attribute(GLuint p, const char *name, GLint size, const void *data, size_t bytes)
{
    GLint at = glGetAttribLocation(p, name);
    if (at < 0)
        fail("找不到属性 %s", name);
    buffer(GL_ARRAY_BUFFER, data, bytes);
    glEnableVertexAttribArray((GLuint)at);
    glVertexAttribPointer((GLuint)at, size, GL_FLOAT, GL_FALSE, 0, NULL);
}

static const GLfloat QUAD[8] = {-0.9f, -0.9f, 0.9f, -0.9f, -0.9f, 0.9f, 0.9f, 0.9f};          /* 三角带 */

/* 立即模式画带纹理坐标的四边形 */
static void immediate_quad(float x0, float y0, float x1, float y1, float z)
{
    glBegin(GL_QUADS);
    glTexCoord2f(0, 0); glVertex3f(x0, y0, z);
    glTexCoord2f(1, 0); glVertex3f(x1, y0, z);
    glTexCoord2f(1, 1); glVertex3f(x1, y1, z);
    glTexCoord2f(0, 1); glVertex3f(x0, y1, z);
    glEnd();
}

static void tilted_view(void)
{
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    glFrustum(-0.6, 0.6, -0.6, 0.6, 1, 10);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glTranslatef(0, 0, -3);
    glRotatef(35, 1, 0, 0);
    glRotatef(40, 0, 1, 0);
}

static void cube(void)
{
    static const GLfloat n[6][3] = {{0, 0, 1}, {0, 0, -1}, {1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}};
    static const GLfloat v[6][4][3] = {
        {{-1, -1, 1}, {1, -1, 1}, {1, 1, 1}, {-1, 1, 1}},     {{1, -1, -1}, {-1, -1, -1}, {-1, 1, -1}, {1, 1, -1}},
        {{1, -1, 1}, {1, -1, -1}, {1, 1, -1}, {1, 1, 1}},     {{-1, -1, -1}, {-1, -1, 1}, {-1, 1, 1}, {-1, 1, -1}},
        {{-1, 1, 1}, {1, 1, 1}, {1, 1, -1}, {-1, 1, -1}},     {{-1, -1, -1}, {1, -1, -1}, {1, -1, 1}, {-1, -1, 1}}};
    glBegin(GL_QUADS);
    for (int f = 0; f < 6; f++) {
        glNormal3fv(n[f]);
        for (int i = 0; i < 4; i++)
            glVertex3fv(v[f][i]);
    }
    glEnd();
}

/* --- GLSL（IR 由 macOS 的 libGLProgrammability 生成） --- */
static void case_glsl_uniform(void)
{
    static GLuint p;
    static const GLfloat color[12] = {1, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1, 0};
    static const GLfloat turn[16] = {0.8f, 0.3f, 0, 0, -0.3f, 0.8f, 0, 0, 0, 0, 1, 0, 0.05f, -0.05f, 0, 1};
    if (!p) {
        p = program("#version 120\nattribute vec2 pos; attribute vec3 col; uniform mat4 turn; varying vec3 c;\n"
                    "void main() { c = col; gl_Position = turn * vec4(pos, 0.0, 1.0); }",
                    "#version 120\nvarying vec3 c; uniform vec4 tint; void main() { gl_FragColor = vec4(c, 1.0) * tint; }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
        attribute(p, "col", 3, color, sizeof color);
    }
    glUniformMatrix4fv(glGetUniformLocation(p, "turn"), 1, GL_FALSE, turn);
    glUniform4f(glGetUniformLocation(p, "tint"), 1, 0.7f, 0.9f, 1);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

static void case_glsl_texture(void)
{
    static GLuint p, a, b;
    if (!p) {
        a = pattern(64, 64, 0);
        b = pattern(61, 53, 1);
        p = program("#version 120\nattribute vec2 pos; varying vec2 uv; void main() { uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }",
                    "#version 120\nvarying vec2 uv; uniform sampler2D first, second;\n"
                    "void main() { gl_FragColor = mix(texture2D(first, uv), texture2D(second, uv.yx), 0.4); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
    }
    glActiveTexture(GL_TEXTURE3);
    glBindTexture(GL_TEXTURE_2D, a);
    glActiveTexture(GL_TEXTURE1);
    glBindTexture(GL_TEXTURE_2D, b);
    glUniform1i(glGetUniformLocation(p, "first"), 3);
    glUniform1i(glGetUniformLocation(p, "second"), 1);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

/* 13 个属性各用一个 VBO：渲染器把顶点缓冲绑在 2–17 号，覆盖到早先与固定管线 uniform 相撞的 12 号 */
static void case_glsl_many_attributes(void)
{
    enum { EXTRA = 12 };
    static GLuint p;
    if (!p) {
        char source[2048];
        int used = snprintf(source, sizeof source, "#version 120\nattribute vec2 pos; varying vec3 c; uniform vec3 gain;\n");
        for (int i = 0; i < EXTRA; i++)
            used += snprintf(source + used, sizeof source - (size_t)used, "attribute float a%d;\n", i);
        used += snprintf(source + used, sizeof source - (size_t)used, "void main() { vec3 s = vec3(0.0);\n");
        for (int i = 0; i < EXTRA; i++)
            used += snprintf(source + used, sizeof source - (size_t)used, "s.%c += a%d;\n", "xyz"[i % 3], i);
        snprintf(source + used, sizeof source - (size_t)used, "c = s * gain; gl_Position = vec4(pos, 0.0, 1.0); }");
        p = program(source, "#version 120\nvarying vec3 c; void main() { gl_FragColor = vec4(c, 1.0); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
        for (int i = 0; i < EXTRA; i++) {
            char name[8];
            GLfloat v[4];
            for (int k = 0; k < 4; k++)
                v[k] = i / 3 == k ? 0.2f * (float)(k + 1) : 0.05f * (float)(i % 3);   /* 每个顶点、每个通道的和都不同，缓冲绑串能看出来 */
            snprintf(name, sizeof name, "a%d", i);
            attribute(p, name, 1, v, sizeof v);
        }
    }
    glUniform3f(glGetUniformLocation(p, "gain"), 0.8f, 0.7f, 0.6f);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

static void uniform_block(GLuint p, const char *name, GLuint binding, const GLfloat *data, size_t size)
{
    GLuint index = p_glGetUniformBlockIndex(p, name);
    if (index == 0xffffffffu)
        fail("找不到 uniform block %s", name);
    p_glUniformBlockBinding(p, index, binding);
    p_glBindBufferBase(UNIFORM_BUFFER, binding, buffer(UNIFORM_BUFFER, data, size));
}

/* 顶点、片元各两个 uniform block，再加默认 uniform */
static void case_glsl_ubo(void)
{
    static GLuint p, vao;
    if (!vao) {
        static const GLfloat scale[4] = {0.7f, 0.8f, 0.1f, -0.05f}, shear[4] = {1, 0.2f, -0.15f, 1};
        static const GLfloat low[4] = {0.9f, 0.2f, 0.1f, 1}, high[4] = {0.1f, 0.6f, 0.9f, 1};
        p_glGenVertexArrays(1, &vao);
        p_glBindVertexArray(vao);
        p = program("#version 150\nin vec2 pos; out vec2 uv; uniform float grow;\n"
                    "layout(std140) uniform Scale { vec4 scale; }; layout(std140) uniform Shear { vec4 shear; };\n"
                    "void main() { uv = pos * 0.5 + 0.5; vec2 q = mat2(shear.xy, shear.zw) * pos;\n"
                    "gl_Position = vec4(q * scale.xy * grow + scale.zw, 0.0, 1.0); }",
                    "#version 150\nin vec2 uv; out vec4 color; uniform vec4 add;\n"
                    "layout(std140) uniform Low { vec4 low; }; layout(std140) uniform High { vec4 high; };\n"
                    "void main() { color = mix(low, high, uv.x) + add * uv.y; }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
        uniform_block(p, "Scale", 0, scale, sizeof scale);
        uniform_block(p, "Shear", 1, shear, sizeof shear);
        uniform_block(p, "Low", 2, low, sizeof low);
        uniform_block(p, "High", 3, high, sizeof high);
    }
    glUniform1f(glGetUniformLocation(p, "grow"), 1.1f);
    glUniform4f(glGetUniformLocation(p, "add"), 0, 0.2f, 0, 0);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

/* glsl_ubo 画不对时拆开看：只有一个 block，没有默认 uniform */
static void one_block(int in_vertex)
{
    static GLuint p, vao;
    if (!vao) {
        static const GLfloat value[4] = {0.7f, 0.5f, 0.2f, 1};
        p_glGenVertexArrays(1, &vao);
        p_glBindVertexArray(vao);
        p = in_vertex
            ? program("#version 150\nin vec2 pos; out vec2 uv; layout(std140) uniform Value { vec4 value; };\n"
                      "void main() { uv = pos * 0.5 + 0.5; gl_Position = vec4(pos * value.xy + value.zz, 0.0, 1.0); }",
                      "#version 150\nin vec2 uv; out vec4 color; void main() { color = vec4(uv, 0.5, 1.0); }")
            : program("#version 150\nin vec2 pos; out vec2 uv; void main() { uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }",
                      "#version 150\nin vec2 uv; out vec4 color; layout(std140) uniform Value { vec4 value; };\n"
                      "void main() { color = vec4(value.xyz * uv.x, 1.0); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
        uniform_block(p, "Value", 0, value, sizeof value);
    }
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

static void case_ubo_vertex(void) { one_block(1); }
static void case_ubo_fragment(void) { one_block(0); }

/* 非 0 的 baseVertex：A8X 不支持，agx_shim.c 改写索引 */
/* 索引每帧用 glBufferSubData 换一次：画的时候 GPU 多半还没拷完，agx_shim.c 读到旧索引就会画成一片空白 */
static void case_glsl_base_vertex(void)
{
    static const GLushort stale[6] = {0, 0, 0, 0, 0, 0}, index[6] = {0, 1, 2, 2, 1, 3};
    static GLuint p, vao, elements;
    if (!vao) {
        static const GLfloat pos[16] = {0, 0, 0, 0, 0, 0, 0, 0, -0.9f, -0.9f, 0.9f, -0.9f, -0.9f, 0.9f, 0.9f, 0.9f};
        p_glGenVertexArrays(1, &vao);
        p_glBindVertexArray(vao);
        p = program("#version 150\nin vec2 pos; out vec2 uv; void main() { uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }",
                    "#version 150\nin vec2 uv; out vec4 color; void main() { color = vec4(uv, 0.5, 1.0); }");
        glUseProgram(p);
        attribute(p, "pos", 2, pos, sizeof pos);
        elements = buffer(GL_ELEMENT_ARRAY_BUFFER, stale, sizeof stale);
    }
    glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, elements);
    glBufferSubData(GL_ELEMENT_ARRAY_BUFFER, 0, sizeof stale, stale);
    p_glDrawElementsBaseVertex(GL_TRIANGLES, 6, GL_UNSIGNED_SHORT, NULL, 4);
    glBufferSubData(GL_ELEMENT_ARRAY_BUFFER, 0, sizeof index, index);
    p_glDrawElementsBaseVertex(GL_TRIANGLES, 6, GL_UNSIGNED_SHORT, NULL, 4);
}

static void case_glsl_instanced(void)
{
    static GLuint p, vao;
    if (!vao) {
        p_glGenVertexArrays(1, &vao);
        p_glBindVertexArray(vao);
        p = program("#version 150\nin vec2 pos; flat out vec3 c; uniform float cell;\n"
                    "void main() { vec2 at = vec2(gl_InstanceID % 4, gl_InstanceID / 4); c = vec3(at / 3.0, 0.6);\n"
                    "gl_Position = vec4(pos * cell + (at - 1.5) * 0.48, 0.0, 1.0); }",
                    "#version 150\nflat in vec3 c; out vec4 color; void main() { color = vec4(c, 1.0); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
    }
    glUniform1f(glGetUniformLocation(p, "cell"), 0.22f);
    p_glDrawArraysInstanced(GL_TRIANGLE_STRIP, 0, 4, 16);
}

/* --- 固定管线（IR 由桌面版 GL 插件生成） --- */
static void case_ffp_matrix(void)
{
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    glOrtho(-1.2, 1.2, -1.2, 1.2, -1, 1);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glRotatef(25, 0, 0, 1);
    glScalef(1, 0.8f, 1);
    glBegin(GL_TRIANGLES);
    glColor3f(1, 0, 0); glVertex2f(-1, -1);
    glColor3f(0, 1, 0); glVertex2f(1, -1);
    glColor3f(0, 0, 1); glVertex2f(0, 1);
    glEnd();
}

/* 四边形、扇形、多边形与 8 位索引：Metal 没有，渲染器要用计算着色器改写索引 */
static void case_ffp_primitives(void)
{
    static const GLfloat v[16] = {-0.9f, 0.1f, -0.1f, 0.1f, -0.1f, 0.9f, -0.9f, 0.9f, 0.1f, 0.1f, 0.9f, 0.1f, 0.9f, 0.9f, 0.1f, 0.9f};
    static const GLubyte index[8] = {0, 1, 2, 3, 4, 5, 6, 7};
    glColor3f(0.9f, 0.6f, 0.2f);
    glEnableClientState(GL_VERTEX_ARRAY);
    glVertexPointer(2, GL_FLOAT, 0, v);
    glDrawElements(GL_QUADS, 8, GL_UNSIGNED_BYTE, index);
    glDisableClientState(GL_VERTEX_ARRAY);
    for (int kind = 0; kind < 2; kind++) {
        glColor3f(0.2f, kind ? 0.8f : 0.3f, 0.9f);
        glBegin(kind ? GL_POLYGON : GL_TRIANGLE_FAN);
        for (int i = 0; i < 7; i++) {
            float angle = (float)i * 6.2831853f / 7;
            glVertex2f((kind ? 0.5f : -0.5f) + 0.4f * cosf(angle), -0.5f + 0.4f * sinf(angle));
        }
        glEnd();
    }
}

static void light(void)
{
    static const GLfloat at[4] = {2, 3, 4, 0}, spot[4] = {-2, 1, 3, 1}, warm[4] = {0.8f, 0.7f, 0.5f, 1}, cold[4] = {0.2f, 0.3f, 0.6f, 1};
    static const GLfloat diffuse[4] = {0.8f, 0.5f, 0.4f, 1}, ambient[4] = {0.2f, 0.2f, 0.3f, 1};
    glEnable(GL_LIGHTING);
    glEnable(GL_LIGHT0);
    glEnable(GL_LIGHT1);
    glLightfv(GL_LIGHT0, GL_POSITION, at);
    glLightfv(GL_LIGHT0, GL_DIFFUSE, warm);
    glLightfv(GL_LIGHT1, GL_POSITION, spot);
    glLightfv(GL_LIGHT1, GL_DIFFUSE, cold);
    glLightf(GL_LIGHT1, GL_LINEAR_ATTENUATION, 0.1f);
    glMaterialfv(GL_FRONT, GL_DIFFUSE, diffuse);
    glMaterialfv(GL_FRONT, GL_AMBIENT, ambient);
}

static void case_ffp_lighting(void)
{
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    light();
    tilted_view();
    glEnable(GL_DEPTH_TEST);
    glEnable(GL_NORMALIZE);
    glScalef(0.75f, 0.75f, 0.75f);
    cube();
}

static void case_ffp_texture(void)
{
    static GLuint a, b;
    static const GLfloat constant[4] = {0.2f, 0.1f, 0.3f, 0.5f};
    if (!a) {
        a = pattern(64, 64, 0);
        b = pattern(32, 32, 1);
    }
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, a);
    glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_MODULATE);
    glActiveTexture(GL_TEXTURE1);
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, b);
    glTexEnvi(GL_TEXTURE_ENV, GL_TEXTURE_ENV_MODE, GL_BLEND);
    glTexEnvfv(GL_TEXTURE_ENV, GL_TEXTURE_ENV_COLOR, constant);
    glMatrixMode(GL_TEXTURE);                                /* 纹理矩阵也是 uniform */
    glLoadIdentity();
    glScalef(0.5f, 0.5f, 1);
    glColor3f(1, 0.9f, 0.8f);
    glBegin(GL_QUADS);
    for (int i = 0; i < 4; i++) {
        float x = (float)(i == 1 || i == 2), y = (float)(i >= 2);
        glMultiTexCoord2f(GL_TEXTURE0, x, y);
        glMultiTexCoord2f(GL_TEXTURE1, y, x);
        glVertex2f(x * 1.8f - 0.9f, y * 1.8f - 0.9f);
    }
    glEnd();
}

static void case_ffp_fog(void)
{
    static const GLfloat fog[4] = {0.5f, 0.6f, 0.8f, 1};
    tilted_view();
    glEnable(GL_FOG);
    glFogi(GL_FOG_MODE, GL_LINEAR);
    glFogf(GL_FOG_START, 1);                                 /* 四边形深度 1.68–4.32，全在范围内：雾可以按顶点或按像素算， */
    glFogf(GL_FOG_END, 5);                                   /* 碰到截断两者就不同 */
    glFogfv(GL_FOG_COLOR, fog);
    glColor3f(0.9f, 0.3f, 0.1f);
    immediate_quad(-1.2f, -1.2f, 1.2f, 1.2f, 0);
}

/* --- 靠 pluginData 传给插件的状态：由中继写进着色器（glvm_relay.c 的 add_state） --- */
static void case_state_alpha_test(void)
{
    static GLuint t;
    if (!t)
        t = pattern(64, 64, 2);
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, t);
    glEnable(GL_ALPHA_TEST);
    glAlphaFunc(GL_GREATER, 0.5f);
    immediate_quad(-0.9f, -0.9f, 0.9f, 0.9f, 0);
}

/* 8 种比较函数各画三块：alpha 小于、等于、大于参考值。平面着色，免得插值误差影响“等于” */
static void case_state_alpha_funcs(void)
{
    static const GLfloat alpha[3] = {0.25f, 0.5f, 1};
    glEnable(GL_ALPHA_TEST);
    glShadeModel(GL_FLAT);
    for (int f = 0; f < 8; f++) {
        glAlphaFunc((GLenum)(GL_NEVER + f), 0.5f);
        for (int i = 0; i < 3; i++) {
            float x = -0.9f + 0.45f * (float)(f % 4), y = (f < 4 ? 0.0f : -0.9f) + 0.28f * (float)i;
            glColor4f(0.3f + 0.3f * (float)i, 0.8f, 0.1f * (float)f, alpha[i]);
            immediate_quad(x, y, x + 0.4f, y + 0.25f, 0);
        }
    }
}

static void case_state_clip_plane(void)
{
    static const GLdouble plane[4] = {1, 0.5, 0, 0};
    glClipPlane(GL_CLIP_PLANE0, plane);
    glEnable(GL_CLIP_PLANE0);
    glColor3f(0.3f, 0.8f, 0.5f);
    immediate_quad(-0.9f, -0.9f, 0.9f, 0.9f, 0);
}

/* 平面按设置时的模型视图矩阵变到眼坐标；画的时候换一个矩阵、再加投影，平面在哪个坐标系里算错都看得出来 */
static void case_state_clip_matrix(void)
{
    static const GLdouble left[4] = {1, 0.3, 0, 0.4}, top[4] = {0, -1, 0, 0.5};
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    glFrustum(-0.6, 0.6, -0.6, 0.6, 1, 10);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glTranslatef(0.2f, 0, -2);
    glClipPlane(GL_CLIP_PLANE1, left);
    glClipPlane(GL_CLIP_PLANE4, top);                         /* 编号不连续：数据里只放开着的，按编号从小到大 */
    glEnable(GL_CLIP_PLANE1);
    glEnable(GL_CLIP_PLANE4);
    glRotatef(35, 0, 1, 0);
    glRotatef(20, 0, 0, 1);
    glColor3f(0.9f, 0.5f, 0.2f);
    immediate_quad(-1, -1, 1, 1, 0);
}

/* 同样两项状态，着色器换成 GLSL */
static void case_state_glsl(void)
{
    static GLuint p;
    static const GLdouble plane[4] = {1, 0.5, 0, 0.3};
    if (!p)
        p = program("#version 120\nvarying vec2 at; void main() { at = gl_Vertex.xy; gl_ClipVertex = gl_ModelViewMatrix * gl_Vertex;\n"
                    "gl_Position = gl_ModelViewProjectionMatrix * gl_Vertex; }",
                    "#version 120\nvarying vec2 at; void main() { gl_FragColor = vec4(0.2, 0.6, 0.9, 0.5 + at.y * 0.5); }");
    glUseProgram(p);
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    glOrtho(-1.5, 1.5, -1.2, 1.2, -1, 1);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glClipPlane(GL_CLIP_PLANE0, plane);
    glEnable(GL_CLIP_PLANE0);
    glEnable(GL_ALPHA_TEST);
    glAlphaFunc(GL_LESS, 0.7f);
    glRotatef(15, 0, 0, 1);
    immediate_quad(-1, -1, 1, 1, 0);
    glUseProgram(0);
}

static void case_state_flat_shade(void)
{
    glShadeModel(GL_FLAT);
    glBegin(GL_TRIANGLES);
    glColor3f(1, 0, 0); glVertex2f(-0.9f, -0.9f);
    glColor3f(0, 1, 0); glVertex2f(0.9f, -0.9f);
    glColor3f(0, 0, 1); glVertex2f(0, 0.9f);
    glEnd();
}

static void case_state_two_side(void)
{
    static const GLfloat front[4] = {0.9f, 0.1f, 0.1f, 1}, back[4] = {0.1f, 0.8f, 0.2f, 1}, at[4] = {0, 0, -1, 0};
    glEnable(GL_LIGHTING);
    glEnable(GL_LIGHT0);
    glLightfv(GL_LIGHT0, GL_POSITION, at);
    glLightModeli(GL_LIGHT_MODEL_TWO_SIDE, 1);
    glMaterialfv(GL_FRONT, GL_AMBIENT_AND_DIFFUSE, front);
    glMaterialfv(GL_BACK, GL_AMBIENT_AND_DIFFUSE, back);
    glNormal3f(0, 0, 1);
    glFrontFace(GL_CW);                                      /* 下面的四边形成了背面 */
    immediate_quad(-0.9f, -0.9f, 0.9f, 0.9f, 0);
}

/* ColorSync 实用工具画点用的状态。点大小不起作用时每个点只剩一个像素；平滑不起作用时圆变成方块，
 * 四角多出的像素要明显超过边缘覆盖的差别，所以点画得大、单独一例 */
static void case_state_points(void)
{
    glPointSize(9);
    glBegin(GL_POINTS);
    for (int y = 0; y < 8; y++)
        for (int x = 0; x < 9; x++) {
            glColor3f(0.2f + 0.1f * (float)x, 1 - 0.1f * (float)y, 0.9f);
            glVertex2f(-0.88f + 0.22f * (float)x, -0.8f + 0.22f * (float)y);
        }
    glEnd();
}

static void case_state_points_smooth(void)
{
    glEnable(GL_BLEND);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
    glEnable(GL_POINT_SMOOTH);
    glPointSize(48);
    glBegin(GL_POINTS);
    for (int y = 0; y < 3; y++)
        for (int x = 0; x < 3; x++) {
            glColor3f(0.4f + 0.3f * (float)x, 1 - 0.3f * (float)y, 0.3f);
            glVertex2f(-0.6f + 0.6f * (float)x, -0.6f + 0.6f * (float)y);
        }
    glEnd();
}

/* Grapher 画线用的状态：线宽、平滑、折线和闭合折线。边缘不平滑就差 6.2% 左右 */
static void case_state_lines(void)
{
    glEnable(GL_LINE_SMOOTH);
    glEnable(GL_BLEND);
    glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
    glLineWidth(5);
    glBegin(GL_LINES);
    for (int i = 0; i < 4; i++) {
        glColor3f(1, 0.3f * (float)i, 0.2f);
        glVertex2f(-0.95f, -0.9f + 0.1f * (float)i);
        glVertex2f(0.95f, -0.8f + 0.1f * (float)i);
    }
    glEnd();
    glColor3f(0.4f, 1, 0.5f);
    glBegin(GL_LINE_STRIP);
    for (int i = 0; i < 8; i++)
        glVertex2f(-0.95f + 0.27f * (float)i, i & 1 ? 0.95f : 0.7f);
    glEnd();
    glColor3f(1, 0.5f, 1);
    glBegin(GL_LINE_LOOP);
    glVertex2f(-0.95f, -0.45f);
    glVertex2f(0.95f, -0.45f);
    glVertex2f(0.95f, 0.6f);
    glVertex2f(-0.95f, 0.6f);
    glEnd();
}

/* 虚线：横竖两个方向、倍数、折线上接着数、加平滑 */
static void case_state_dashes(void)
{
    glEnable(GL_LINE_STIPPLE);
    glLineWidth(9);
    glLineStipple(3, 0x0F3F);
    glBegin(GL_LINES);
    for (int i = 0; i < 4; i++) {
        glColor3f(1, 0.3f * (float)i, 0.2f);
        glVertex2f(i & 1 ? 0.95f : -0.95f, -0.9f + 0.2f * (float)i);
        glVertex2f(i & 1 ? -0.95f : 0.95f, -0.85f + 0.2f * (float)i);
    }
    glEnd();
    glLineStipple(6, 0x7777);
    glColor3f(0.4f, 1, 0.5f);
    glBegin(GL_LINE_STRIP);
    for (int i = 0; i < 6; i++)
        glVertex2f(-0.9f + 0.35f * (float)i, i & 1 ? 0.9f : 0.1f);
    glEnd();
}

static void case_state_polygon_stipple(void)
{
    GLubyte pattern[128];
    for (int i = 0; i < 128; i++)
        pattern[i] = (GLubyte)(i / 4 & 4 ? 0xF1 : i % 4 == 0 ? 0xFF : 0x18);      /* 左右、上下都不对称 */
    glPolygonStipple(pattern);
    glEnable(GL_POLYGON_STIPPLE);
    glColor3f(0.9f, 0.7f, 0.2f);
    immediate_quad(-0.9f, -0.9f, 0.9f, 0.9f, 0);
}

/* ColorSync 实用工具用的状态：多边形线框叠在填充面上，填充面用多边形偏移让开 */
static void case_state_wireframe(void)
{
    tilted_view();
    glEnable(GL_DEPTH_TEST);
    glEnable(GL_POLYGON_OFFSET_FILL);
    glPolygonOffset(1, 1);
    glColor3f(0.2f, 0.4f, 0.8f);
    cube();
    glDisable(GL_POLYGON_OFFSET_FILL);
    glPolygonMode(GL_FRONT_AND_BACK, GL_LINE);
    glLineWidth(6);
    glColor3f(1, 0.9f, 0.2f);
    cube();
}

/* 国际象棋、Grapher 的倒影和剖面：深度模板合用的缓冲，显示列表里画，模板挑出一块再盖色 */
static void case_state_stencil(void)
{
    static GLuint fbo, depth, list;
    if (!list) {
        p_glGenFramebuffers(1, &fbo);
        p_glBindFramebuffer(FRAMEBUFFER, fbo);
        p_glFramebufferTexture2D(FRAMEBUFFER, COLOR0, GL_TEXTURE_2D, canvas_texture, 0);
        p_glGenRenderbuffers(1, &depth);
        p_glBindRenderbuffer(RENDERBUFFER, depth);
        p_glRenderbufferStorage(RENDERBUFFER, DEPTH24_STENCIL8, W, H);
        p_glFramebufferRenderbuffer(FRAMEBUFFER, DEPTH_ATTACHMENT, RENDERBUFFER, depth);
        p_glFramebufferRenderbuffer(FRAMEBUFFER, STENCIL_ATTACHMENT, RENDERBUFFER, depth);
        if (p_glCheckFramebufferStatus(FRAMEBUFFER) != FRAMEBUFFER_OK)
            fail("深度模板 FBO 不完整");
        list = glGenLists(1);
        glNewList(list, GL_COMPILE);
        cube();
        glEndList();
    }
    p_glBindFramebuffer(FRAMEBUFFER, fbo);
    glClearStencil(0);
    glClear(GL_DEPTH_BUFFER_BIT | GL_STENCIL_BUFFER_BIT);
    tilted_view();
    glEnable(GL_DEPTH_TEST);
    glEnable(GL_STENCIL_TEST);
    glStencilFunc(GL_ALWAYS, 1, 0xff);
    glStencilOp(GL_KEEP, GL_KEEP, GL_REPLACE);
    glColor3f(0.3f, 0.6f, 0.4f);
    glCallList(list);
    glMatrixMode(GL_PROJECTION);
    glLoadIdentity();
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glDisable(GL_DEPTH_TEST);
    glStencilFunc(GL_EQUAL, 1, 0xff);
    glStencilOp(GL_KEEP, GL_KEEP, GL_KEEP);
    glColor3f(0.9f, 0.5f, 0.1f);
    immediate_quad(-0.9f, -0.2f, 0.9f, 0.3f, 0);             /* 只该盖住立方体 */
    glStencilFunc(GL_NOTEQUAL, 1, 0xff);
    glColor3f(0.2f, 0.2f, 0.7f);
    immediate_quad(-0.9f, 0.5f, 0.9f, 0.9f, 0);              /* 只该画在立方体外 */
}

/* --- ARB 汇编程序（桌面版插件） --- */
static GLuint arb(GLenum target, const char *source)
{
    GLuint id;
    GLint at = -1;
    p_glGenProgramsARB(1, &id);
    p_glBindProgramARB(target, id);
    p_glProgramStringARB(target, ASCII_ARB, (GLsizei)strlen(source), source);
    glGetIntegerv(ERROR_POSITION_ARB, &at);
    if (at != -1)
        fail("ARB 程序第 %d 字节出错：%s", at, (const char *)glGetString(ERROR_STRING_ARB));
    return id;
}

static void case_arb_program(void)
{
    static GLuint vp, texture;
    if (!vp) {
        texture = pattern(64, 64, 0);
        vp = arb(VERTEX_ARB, "!!ARBvp1.0\nPARAM mvp[4] = { state.matrix.mvp };\nPARAM tint = program.local[0];\n"
                             "DP4 result.position.x, mvp[0], vertex.position;\nDP4 result.position.y, mvp[1], vertex.position;\n"
                             "DP4 result.position.z, mvp[2], vertex.position;\nDP4 result.position.w, mvp[3], vertex.position;\n"
                             "MUL result.color, vertex.color, tint;\nMOV result.texcoord[0], vertex.texcoord[0];\nEND\n");
        arb(FRAGMENT_ARB, "!!ARBfp1.0\nPARAM gain = program.local[1];\nPARAM bias = program.env[0];\nTEMP c;\n"
                          "TEX c, fragment.texcoord[0], texture[0], 2D;\nMUL c, c, fragment.color;\n"
                          "MAD result.color, c, gain, bias;\nEND\n");
    }
    glEnable(VERTEX_ARB);
    glEnable(FRAGMENT_ARB);
    p_glProgramLocalParameter4fARB(VERTEX_ARB, 0, 1, 0.8f, 0.6f, 1);
    p_glProgramLocalParameter4fARB(FRAGMENT_ARB, 1, 0.8f, 0.9f, 1, 1);
    p_glProgramEnvParameter4fARB(FRAGMENT_ARB, 0, 0.1f, 0.05f, 0, 0);
    glMatrixMode(GL_MODELVIEW);
    glLoadIdentity();
    glRotatef(20, 0, 0, 1);
    glBindTexture(GL_TEXTURE_2D, texture);
    glColor3f(1, 1, 1);
    immediate_quad(-0.7f, -0.7f, 0.7f, 0.7f, 0);
}

/* --- 缓冲搬运 --- */
static void case_render_to_texture(void)
{
    static GLuint target, fbo;
    if (!fbo) {
        target = make_texture(127, 113, GL_RGBA8, GL_RGBA, GL_UNSIGNED_BYTE, NULL, GL_LINEAR);
        fbo = framebuffer_for(target, 127, 113, 0);
    }
    p_glBindFramebuffer(FRAMEBUFFER, fbo);
    glViewport(0, 0, 127, 113);
    glClearColor(0.8f, 0.8f, 0.2f, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    glDisable(GL_TEXTURE_2D);
    glColor3f(0.1f, 0.3f, 0.9f);
    immediate_quad(-0.5f, -0.6f, 0.7f, 0.4f, 0);
    p_glBindFramebuffer(FRAMEBUFFER, canvas);
    glViewport(0, 0, W, H);
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, target);
    glColor3f(1, 1, 1);
    immediate_quad(-0.9f, -0.9f, 0.9f, 0.9f, 0);
}

static void case_mipmap(void)
{
    static GLuint t;
    if (!t) {
        t = pattern(512, 512, 0);
        p_glGenerateMipmap(GL_TEXTURE_2D);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_NEAREST);
    }
    glEnable(GL_TEXTURE_2D);
    glBindTexture(GL_TEXTURE_2D, t);
    immediate_quad(-0.53f, -0.51f, 0.53f, 0.51f, 0);         /* 约 1/4 大小，取第 2 级 */
}

/* 小纹理：iPadOS 对它答"可以走 CPU 生成 mipmap"，macOS 的渲染器在那条路上直接 abort（agx_shim.c 的 canGenerateMipmapLevels）。
 * 画面比纹理大得多，用偏移量把采样推到第 2 级（4x4）。 */
static void case_mipmap_small(void)
{
    static GLuint p, t;
    if (!p) {
        t = pattern(16, 16, 0);
        p_glGenerateMipmap(GL_TEXTURE_2D);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_NEAREST);
        p = program("#version 120\nattribute vec2 pos; varying vec2 uv; void main() { uv = pos / 1.8 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }",
                    "#version 120\nvarying vec2 uv; uniform sampler2D image; void main() { gl_FragColor = texture2D(image, uv, 5.8); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
    }
    glBindTexture(GL_TEXTURE_2D, t);
    glUniform1i(glGetUniformLocation(p, "image"), 0);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

/* 六个面颜色不同，每个面的四个象限明暗不同，方向取错、面取错都看得出来。最近点采样：不比较面与面交界处的过滤 */
static void case_cubemap(void)
{
    static const unsigned char face_color[6][3] = {{250, 60, 60}, {60, 250, 60}, {60, 60, 250}, {250, 250, 60}, {60, 250, 250}, {250, 60, 250}};
    static GLuint p, t;
    if (!p) {
        glGenTextures(1, &t);
        glBindTexture(GL_TEXTURE_CUBE_MAP, t);
        glTexParameteri(GL_TEXTURE_CUBE_MAP, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
        glTexParameteri(GL_TEXTURE_CUBE_MAP, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
        glTexParameteri(GL_TEXTURE_CUBE_MAP, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
        glTexParameteri(GL_TEXTURE_CUBE_MAP, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
        for (int f = 0; f < 6; f++) {
            unsigned char data[8 * 8 * 4];
            for (int i = 0; i < 64; i++) {
                int shade = 4 - (i % 8 >= 4) - 2 * (i / 8 >= 4);
                for (int k = 0; k < 3; k++)
                    data[i * 4 + k] = (unsigned char)(face_color[f][k] * shade / 4);
                data[i * 4 + 3] = 255;
            }
            glTexImage2D(GL_TEXTURE_CUBE_MAP_POSITIVE_X + (GLenum)f, 0, GL_RGBA8, 8, 8, 0, GL_RGBA, GL_UNSIGNED_BYTE, data);
        }
        p = program("#version 120\nattribute vec2 pos; varying vec2 at; void main() { at = pos / 0.9; gl_Position = vec4(pos, 0.0, 1.0); }",
                    "#version 120\nvarying vec2 at; uniform samplerCube sky;\n"
                    "void main() { float a = at.x * 3.14159; gl_FragColor = textureCube(sky, vec3(cos(a), at.y * 2.0, sin(a))); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
    }
    glBindTexture(GL_TEXTURE_CUBE_MAP, t);
    glUniform1i(glGetUniformLocation(p, "sky"), 0);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

/* S3TC：左边 DXT1 直接上传，右边 DXT5 经像素缓冲对象上传（agx_bc.c 里是两条路） */
static void case_compressed_texture(void)
{
    enum { DXT1 = 0x83F0, DXT5 = 0x83F3, UNPACK_BUFFER = 0x88EC, BLOCKS = 8 };
    static GLuint t[2];
    if (!t[0]) {
        unsigned char dxt1[BLOCKS * BLOCKS * 8], dxt5[BLOCKS * BLOCKS * 16];
        for (int i = 0; i < BLOCKS * BLOCKS; i++) {
            unsigned r = (unsigned)(i % BLOCKS) * 31 / (BLOCKS - 1), g = (unsigned)(i / BLOCKS) * 63 / (BLOCKS - 1);
            unsigned c0 = r << 11 | g << 5 | 31, c1 = r << 11 | g << 5;                   /* c0 > c1：四色模式 */
            unsigned char color[8] = {(unsigned char)c0, (unsigned char)(c0 >> 8), (unsigned char)c1, (unsigned char)(c1 >> 8),
                                      0x00, 0xaa, 0xff, 0x55};                             /* 每行一种颜色 */
            unsigned char alpha[8] = {255, (unsigned char)(i * 3), 0, 0, 0, 0x49, 0x92, 0x24};      /* 上半端点 0，下半端点 1 */
            memcpy(dxt1 + i * 8, color, 8);
            memcpy(dxt5 + i * 16, alpha, 8);
            memcpy(dxt5 + i * 16 + 8, color, 8);
        }
        for (int i = 0; i < 2; i++) {
            t[i] = make_texture(4, 4, GL_RGBA8, GL_RGBA, GL_UNSIGNED_BYTE, NULL, GL_NEAREST);
            if (i == 0) {
                glCompressedTexImage2D(GL_TEXTURE_2D, 0, DXT1, BLOCKS * 4, BLOCKS * 4, 0, sizeof dxt1, dxt1);
            } else {
                buffer(UNPACK_BUFFER, NULL, sizeof dxt5);
                glBufferSubData(UNPACK_BUFFER, 0, sizeof dxt5, dxt5);
                glCompressedTexImage2D(GL_TEXTURE_2D, 0, DXT5, BLOCKS * 4, BLOCKS * 4, 0, sizeof dxt5, NULL);
                glBindBuffer(UNPACK_BUFFER, 0);
            }
        }
        check("压缩纹理上传");
    }
    glEnable(GL_TEXTURE_2D);
    for (int i = 0; i < 2; i++) {
        glBindTexture(GL_TEXTURE_2D, t[i]);
        immediate_quad(i ? 0.05f : -0.9f, -0.8f, i ? 0.9f : -0.05f, 0.8f, 0);
    }
}

static void multisample(int draw, GLint edge)
{
    static GLuint fbo, color;
    if (!fbo) {
        p_glGenFramebuffers(1, &fbo);
        p_glBindFramebuffer(FRAMEBUFFER, fbo);
        p_glGenRenderbuffers(1, &color);
        p_glBindRenderbuffer(RENDERBUFFER, color);
        p_glRenderbufferStorageMultisample(RENDERBUFFER, 4, GL_RGBA8, W, H);
        p_glFramebufferRenderbuffer(FRAMEBUFFER, COLOR0, RENDERBUFFER, color);
        if (p_glCheckFramebufferStatus(FRAMEBUFFER) != FRAMEBUFFER_OK)
            fail("多重采样 FBO 不完整");
    }
    p_glBindFramebuffer(FRAMEBUFFER, fbo);
    glClearColor(0.2f, 0.3f, 0.6f, 1);                       /* 与画布底色不同：能分清是没解析过来还是没画上 */
    glClear(GL_COLOR_BUFFER_BIT);
    if (draw)
        case_ffp_matrix();
    p_glBindFramebuffer(READ_FRAMEBUFFER, fbo);
    p_glBindFramebuffer(DRAW_FRAMEBUFFER, canvas);
    p_glBlitFramebuffer(edge, edge, W - edge, H - edge, edge, edge, W - edge, H - edge, GL_COLOR_BUFFER_BIT, GL_NEAREST);
    p_glBindFramebuffer(FRAMEBUFFER, canvas);
}

static void case_multisample(void) { multisample(1, 0); }

/* 颜色加深度都多重采样；中途解析一次再接着画，第二次要读回上次存下的颜色和深度 */
static void case_multisample_depth(void)
{
    static GLuint fbo, color, depth;
    if (!fbo) {
        p_glGenFramebuffers(1, &fbo);
        p_glBindFramebuffer(FRAMEBUFFER, fbo);
        p_glGenRenderbuffers(1, &color);
        p_glBindRenderbuffer(RENDERBUFFER, color);
        p_glRenderbufferStorageMultisample(RENDERBUFFER, 4, GL_RGBA8, W, H);
        p_glFramebufferRenderbuffer(FRAMEBUFFER, COLOR0, RENDERBUFFER, color);
        p_glGenRenderbuffers(1, &depth);
        p_glBindRenderbuffer(RENDERBUFFER, depth);
        p_glRenderbufferStorageMultisample(RENDERBUFFER, 4, DEPTH24, W, H);
        p_glFramebufferRenderbuffer(FRAMEBUFFER, DEPTH_ATTACHMENT, RENDERBUFFER, depth);
        if (p_glCheckFramebufferStatus(FRAMEBUFFER) != FRAMEBUFFER_OK)
            fail("多重采样 FBO 不完整");
    }
    p_glBindFramebuffer(FRAMEBUFFER, fbo);
    glClearColor(0.2f, 0.3f, 0.6f, 1);
    glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
    glEnable(GL_DEPTH_TEST);
    for (int i = 0; i < 2; i++) {                            /* 第二个在后面，重叠的部分应被挡住 */
        p_glBindFramebuffer(FRAMEBUFFER, fbo);
        glColor3f(i ? 0.9f : 0.2f, i ? 0.7f : 0.8f, 0.3f);
        immediate_quad(i ? -0.2f : -0.8f, i ? -0.3f : -0.7f, i ? 0.8f : 0.4f, i ? 0.8f : 0.5f, i ? 0.5f : -0.5f);
        p_glBindFramebuffer(READ_FRAMEBUFFER, fbo);
        p_glBindFramebuffer(DRAW_FRAMEBUFFER, canvas);
        p_glBlitFramebuffer(0, 0, W, H, 0, 0, W, H, GL_COLOR_BUFFER_BIT, GL_NEAREST);
    }
    p_glBindFramebuffer(FRAMEBUFFER, canvas);
}
/* multisample 画不对时拆开看：只清屏不画；只解析中间一块（渲染器不走整幅解析的快速路径） */
static void case_multisample_clear(void) { multisample(0, 0); }
static void case_multisample_part(void) { multisample(1, 10); }

/* 同一画面用别的格式再读两次，与 RGBA8 的读回互相核对 */
static void case_readback(void)
{
    static unsigned char rgba[W * H * 4], bgra[W * H * 4];
    static GLfloat rgb[W * H * 3];
    case_ffp_matrix();
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, rgba);
    glReadPixels(0, 0, W, H, GL_RGB, GL_FLOAT, rgb);
    glBindTexture(GL_TEXTURE_2D, canvas_texture);
    glGetTexImage(GL_TEXTURE_2D, 0, GL_BGRA, BGRA_REV_TYPE, bgra);
    glBindTexture(GL_TEXTURE_2D, 0);
    for (int i = 0; i < W * H; i++)
        for (int c = 0; c < 3; c++) {
            int want = rgba[i * 4 + c];
            int as_float = (int)lroundf(rgb[i * 3 + c] * 255), as_bgra = bgra[i * 4 + 2 - c];
            if (abs(as_float - want) > 1 || abs(as_bgra - want) > 1)
                fail("(%d,%d) 通道 %d 读回不一致：RGBA8 %d，RGB float %d，BGRA %d", i % W, i / W, c, want, as_float, as_bgra);
        }
}

/* --- 摄像头那条路：IOSurface 矩形纹理。只在点名或 --all 时跑 --- */
static IOSurfaceRef surface(int w, int h, uint32_t format, int planes)
{
    int32_t width = w, height = h, four = 4;
    int32_t pixel = (int32_t)format;
    CFMutableDictionaryRef d = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    CFNumberRef n;
    IOSurfaceRef s;
#define PUT(dict, key, value) do { n = CFNumberCreate(NULL, kCFNumberSInt32Type, &(value)); CFDictionarySetValue(dict, key, n); CFRelease(n); } while (0)
    PUT(d, kIOSurfaceWidth, width);
    PUT(d, kIOSurfaceHeight, height);
    PUT(d, kIOSurfacePixelFormat, pixel);
    if (planes == 1) {
        PUT(d, kIOSurfaceBytesPerElement, four);
    } else {                                                 /* 两个平面：Y 全尺寸，CbCr 半尺寸；行宽按 64 字节对齐 */
        int32_t row = (w + 63) & ~63, y_size = row * h, uv_size = row * (h / 2), total = (y_size + uv_size + 0x3fff) & ~0x3fff;
        CFMutableArrayRef list = CFArrayCreateMutable(NULL, 0, &kCFTypeArrayCallBacks);
        PUT(d, kIOSurfaceAllocSize, total);
        for (int i = 0; i < 2; i++) {
            CFMutableDictionaryRef p = CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
            int32_t pw = i ? w / 2 : w, ph = i ? h / 2 : h, element = i ? 2 : 1, offset = i ? y_size : 0, size = i ? uv_size : y_size;
            PUT(p, kIOSurfacePlaneWidth, pw);
            PUT(p, kIOSurfacePlaneHeight, ph);
            PUT(p, kIOSurfacePlaneBytesPerElement, element);
            PUT(p, kIOSurfacePlaneBytesPerRow, row);
            PUT(p, kIOSurfacePlaneOffset, offset);
            PUT(p, kIOSurfacePlaneSize, size);
            CFArrayAppendValue(list, p);
            CFRelease(p);
        }
        CFDictionarySetValue(d, kIOSurfacePlaneInfo, list);
        CFRelease(list);
    }
#undef PUT
    s = IOSurfaceCreate(d);
    CFRelease(d);
    if (!s)
        fail("建 IOSurface 失败");
    return s;
}

static GLuint surface_texture(IOSurfaceRef s, int w, int h, GLenum internal, GLenum format, GLenum type, GLuint plane)
{
    GLuint t;
    CGLError error;
    glGenTextures(1, &t);
    glBindTexture(RECTANGLE, t);
    glTexParameteri(RECTANGLE, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(RECTANGLE, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    error = CGLTexImageIOSurface2D(context, RECTANGLE, internal, w, h, format, type, s, plane);
    if (error)
        fail("CGLTexImageIOSurface2D（平面 %u）：%s", plane, CGLErrorString(error));
    return t;
}

static const char RECT_VERTEX[] =
    "#version 120\nattribute vec2 pos; varying vec2 uv; uniform vec2 size;\n"
    "void main() { uv = (pos / 0.9 * 0.5 + 0.5) * size; gl_Position = vec4(pos, 0.0, 1.0); }";

static void case_iosurface_bgra(void)
{
    enum { SW = 640, SH = 480 };
    static GLuint p, t;
    static IOSurfaceRef s;
    if (!p) {
        s = surface(SW, SH, 'BGRA', 1);
        t = surface_texture(s, SW, SH, GL_RGBA, GL_BGRA, BGRA_REV_TYPE, 0);
        p = program(RECT_VERTEX, "#version 120\n#extension GL_ARB_texture_rectangle : require\nvarying vec2 uv; uniform sampler2DRect image;\n"
                                 "void main() { gl_FragColor = vec4(texture2DRect(image, uv).rgb, 1.0); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
    }
    IOSurfaceLock(s, 0, NULL);
    for (int y = 0; y < SH; y++) {
        unsigned char *row = (unsigned char *)IOSurfaceGetBaseAddress(s) + (size_t)y * IOSurfaceGetBytesPerRow(s);
        for (int x = 0; x < SW; x++) {
            row[x * 4] = 90;
            row[x * 4 + 1] = (unsigned char)(y * 255 / (SH - 1));
            row[x * 4 + 2] = (unsigned char)(x * 255 / (SW - 1));
            row[x * 4 + 3] = 255;
        }
    }
    IOSurfaceUnlock(s, 0, NULL);
    glBindTexture(RECTANGLE, t);
    glUniform1i(glGetUniformLocation(p, "image"), 0);
    glUniform2f(glGetUniformLocation(p, "size"), SW, SH);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

static void case_iosurface_420v(void)
{
    enum { SW = 1280, SH = 720 };
    static GLuint p, luma, chroma;
    static IOSurfaceRef s;
    if (!p) {
        s = surface(SW, SH, '420v', 2);
        luma = surface_texture(s, SW, SH, GL_RED, GL_RED, GL_UNSIGNED_BYTE, 0);
        chroma = surface_texture(s, SW / 2, SH / 2, FORMAT_RG, FORMAT_RG, GL_UNSIGNED_BYTE, 1);
        p = program(RECT_VERTEX, "#version 120\n#extension GL_ARB_texture_rectangle : require\nvarying vec2 uv; uniform sampler2DRect luma, chroma;\n"
                                 "void main() { float y = 1.164 * (texture2DRect(luma, uv).r - 0.0627); vec2 c = texture2DRect(chroma, uv * 0.5).rg - 0.5;\n"
                                 "gl_FragColor = vec4(y + 1.793 * c.y, y - 0.213 * c.x - 0.533 * c.y, y + 2.112 * c.x, 1.0); }");
        glUseProgram(p);
        attribute(p, "pos", 2, QUAD, sizeof QUAD);
    }
    IOSurfaceLock(s, 0, NULL);
    for (int plane = 0; plane < 2; plane++) {
        unsigned char *base = IOSurfaceGetBaseAddressOfPlane(s, (size_t)plane);
        size_t stride = IOSurfaceGetBytesPerRowOfPlane(s, (size_t)plane);
        int w = plane ? SW / 2 : SW, h = plane ? SH / 2 : SH;
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++) {
                if (plane) {
                    base[(size_t)y * stride + (size_t)x * 2] = (unsigned char)(90 + x * 70 / w);
                    base[(size_t)y * stride + (size_t)x * 2 + 1] = (unsigned char)(90 + y * 70 / h);
                } else {
                    base[(size_t)y * stride + (size_t)x] = (unsigned char)(60 + (x + y) * 130 / (SW + SH));
                }
            }
    }
    IOSurfaceUnlock(s, 0, NULL);
    glActiveTexture(GL_TEXTURE1);
    glBindTexture(RECTANGLE, chroma);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(RECTANGLE, luma);
    glUniform1i(glGetUniformLocation(p, "luma"), 0);
    glUniform1i(glGetUniformLocation(p, "chroma"), 1);
    glUniform2f(glGetUniformLocation(p, "size"), SW, SH);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

enum { CORE = 1, KNOWN = 2, CAMERA = 4, SPLIT = 8 };         /* 3.2 Core 上下文 / 已知限制 / 只在点名或 --all 时跑 / 只在点名时跑 */
static const struct test {
    const char *name;
    void (*draw)(void);
    int flags;
    double allowed;                                          /* 允许超出容差的像素比例（%）：边缘覆盖规则的差别 */
    const char *what;
} TESTS[] = {
    {"glsl_uniform", case_glsl_uniform, 0, 1, "GLSL + 默认 uniform"},
    {"glsl_texture", case_glsl_texture, 0, 1, "GLSL + 两张纹理"},
    {"glsl_many_attributes", case_glsl_many_attributes, 0, 1, "GLSL + 13 个顶点缓冲"},
    {"glsl_ubo", case_glsl_ubo, CORE, 1, "GLSL + uniform block"},
    {"glsl_instanced", case_glsl_instanced, CORE, 2, "GLSL + 实例化"},
    {"glsl_base_vertex", case_glsl_base_vertex, CORE, 1, "非 0 的 baseVertex"},
    {"ffp_matrix", case_ffp_matrix, 0, 1, "固定管线 + 矩阵"},
    {"ffp_primitives", case_ffp_primitives, 0, 2, "四边形/扇形/多边形 + 8 位索引"},
    {"ffp_lighting", case_ffp_lighting, 0, 1, "固定管线光照 + 深度"},
    {"ffp_texture", case_ffp_texture, 0, 1, "固定管线多重纹理 + 纹理矩阵"},
    {"ffp_fog", case_ffp_fog, 0, 1, "固定管线雾"},
    {"arb_program", case_arb_program, 0, 1, "ARB 顶点/片元程序"},
    {"render_to_texture", case_render_to_texture, 0, 1, "画到纹理再贴回来"},
    {"mipmap", case_mipmap, 0, 2, "生成并使用 mipmap"},
    {"mipmap_small", case_mipmap_small, 0, 2, "小纹理生成 mipmap"},
    {"cubemap", case_cubemap, 0, 3, "立方体贴图六个面"},
    {"compressed_texture", case_compressed_texture, 0, 3, "S3TC 压缩纹理：直接上传 + 像素缓冲对象"},
    {"multisample", case_multisample, 0, 3, "4x 多重采样 + 解析"},
    {"multisample_depth", case_multisample_depth, 0, 3, "多重采样颜色 + 深度，中途解析后接着画"},
    {"readback", case_readback, 0, 1, "三种格式读回互相核对"},
    {"state_alpha_test", case_state_alpha_test, 0, 1, "alpha test（pluginData）"},
    {"state_alpha_funcs", case_state_alpha_funcs, 0, 1, "alpha test 的 8 种比较（pluginData）"},
    {"state_clip_plane", case_state_clip_plane, 0, 1, "用户裁剪面（pluginData）"},
    {"state_clip_matrix", case_state_clip_matrix, 0, 1, "两个裁剪面 + 矩阵（pluginData）"},
    {"state_glsl", case_state_glsl, 0, 1, "GLSL + alpha test + 裁剪面（pluginData）"},
    {"state_flat_shade", case_state_flat_shade, 0, 1, "flat shading"},
    {"state_two_side", case_state_two_side, 0, 1, "双面光照"},
    {"state_points", case_state_points, 0, 1, "点大小"},
    {"state_points_smooth", case_state_points_smooth, 0, 5, "平滑点"},
    {"state_lines", case_state_lines, 0, 3, "线宽、折线"},
    {"state_dashes", case_state_dashes, 0, 6, "虚线"},
    {"state_polygon_stipple", case_state_polygon_stipple, 0, 1, "多边形点画"},
    {"state_wireframe", case_state_wireframe, 0, 5, "多边形线框"},
    {"state_stencil", case_state_stencil, 0, 1, "深度模板缓冲 + 显示列表"},
    {"ubo_vertex", case_ubo_vertex, CORE | SPLIT, 1, "拆分 glsl_ubo：只有顶点的一个 block"},
    {"ubo_fragment", case_ubo_fragment, CORE | SPLIT, 1, "拆分 glsl_ubo：只有片元的一个 block"},
    {"multisample_clear", case_multisample_clear, SPLIT, 3, "拆分 multisample：只清屏再解析"},
    {"multisample_part", case_multisample_part, SPLIT, 3, "拆分 multisample：只解析中间一块"},
    {"iosurface_bgra", case_iosurface_bgra, CAMERA, 1, "BGRA IOSurface 矩形纹理"},
    {"iosurface_420v", case_iosurface_420v, CAMERA, 1, "420v 双平面 IOSurface（摄像头格式）"},
};
enum { TEST_COUNT = sizeof TESTS / sizeof *TESTS };

/* --- 子进程：画一个用例 --- */
static void run_child(const struct test *test, int gpu, int frames)
{
    CGLPixelFormatAttribute attributes[16];
    CGLPixelFormatObj format = NULL;
    GLint count = 0;
    int n = 0;
    CGLError error;
    const char *renderer;

    alarm(CHILD_TIMEOUT);
    if (gpu && getenv("GL_SELFTEST_TRACE"))
        trace_install();                                     /* 要赶在 OpenGL 建设备和队列之前 */
    attributes[n++] = kCGLPFAColorSize;
    attributes[n++] = (CGLPixelFormatAttribute)24;
    attributes[n++] = kCGLPFAAlphaSize;
    attributes[n++] = (CGLPixelFormatAttribute)8;
    if (test->flags & CORE) {
        attributes[n++] = kCGLPFAOpenGLProfile;
        attributes[n++] = (CGLPixelFormatAttribute)kCGLOGLPVersion_3_2_Core;
    }
    if (!gpu) {
        attributes[n++] = kCGLPFARendererID;
        attributes[n++] = (CGLPixelFormatAttribute)kCGLRendererGenericFloatID;
    }
    attributes[n] = (CGLPixelFormatAttribute)0;
    error = CGLChoosePixelFormat(attributes, &format, &count);
    if (error || !format)
        fail("CGLChoosePixelFormat：%s", error ? CGLErrorString(error) : "没有符合的像素格式");
    error = CGLCreateContext(format, NULL, &context);
    CGLDestroyPixelFormat(format);
    if (error)
        fail("CGLCreateContext：%s", CGLErrorString(error));
    error = CGLSetCurrentContext(context);
    if (error)
        fail("CGLSetCurrentContext：%s", CGLErrorString(error));
    renderer = (const char *)glGetString(GL_RENDERER);
    snprintf(out.renderer, sizeof out.renderer, "%s", renderer ? renderer : "?");
    if (gpu == (strstr(out.renderer, "Software") != NULL))
        fail(gpu ? "没有走到 GPU（%s）：gl_renderer 补丁没打？" : "没有得到软件渲染（%s）", out.renderer);

#define LOAD(ret, name, args) \
    p_##name = (ret (*) args)dlsym(RTLD_DEFAULT, #name); \
    if (!p_##name) fail("OpenGL 没有导出 %s", #name);
    FUNCTIONS(LOAD)

    canvas_texture = make_texture(W, H, GL_RGBA8, GL_RGBA, GL_UNSIGNED_BYTE, NULL, GL_NEAREST);
    canvas = framebuffer_for(canvas_texture, W, H, 1);
    glBindTexture(GL_TEXTURE_2D, 0);
    check("准备画布");
    for (int i = 0; i < frames; i++) {
        p_glBindFramebuffer(FRAMEBUFFER, canvas);
        glViewport(0, 0, W, H);
        glClearColor(0.1f, 0.1f, 0.15f, 1);
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT);
        if (!(test->flags & CORE)) {                         /* 每帧从默认状态画起（对象各用例自己留着） */
            glPushAttrib(GL_ALL_ATTRIB_BITS);
            for (int m = 0; m < 3; m++) {
                glMatrixMode(m == 0 ? GL_PROJECTION : m == 1 ? GL_TEXTURE : GL_MODELVIEW);
                glLoadIdentity();
            }
        }
        test->draw();
        if (!(test->flags & CORE))
            glPopAttrib();
        check(test->name);
    }
    glFinish();
    p_glBindFramebuffer(FRAMEBUFFER, canvas);
    glPixelStorei(GL_PACK_ALIGNMENT, 1);
    glReadPixels(0, 0, W, H, GL_RGBA, GL_UNSIGNED_BYTE, out.pixels);
    check("读回");
    if (getenv("GL_SELFTEST_TRACE"))
        usleep(300000);                                      /* 等命令缓冲的完成回调打印完 */
    finish(1);
}

/* --- 父进程 --- */
static int spawn(const char *self, const char *name, int gpu, int frames, const char *path)
{
    char count[16];
    pid_t pid;
    int status;

    unlink(path);
    snprintf(count, sizeof count, "%d", frames);
    fflush(NULL);
    pid = fork();
    if (pid < 0) {
        perror("fork");
        exit(2);
    }
    if (pid == 0) {
        execl(self, self, "--child", name, gpu ? "gpu" : "cpu", count, path, (char *)NULL);
        _exit(127);
    }
    while (waitpid(pid, &status, 0) < 0)
        if (errno != EINTR) {
            perror("waitpid");
            exit(2);
        }
    return status;
}

/* 读子进程的结果；没有结果时在 message 里写它是怎么死的。返回是否画成 */
static int load(const char *path, int status, struct result *r)
{
    FILE *f = fopen(path, "rb");
    size_t got = f ? fread(r, sizeof *r, 1, f) : 0;
    if (f)
        fclose(f);
    if (got == 1 && r->magic == MAGIC)
        return r->ok != 0;
    memset(r, 0, sizeof *r);
    if (WIFSIGNALED(status) && WTERMSIG(status) == SIGALRM)
        snprintf(r->message, sizeof r->message, "超过 %d 秒没画完", CHILD_TIMEOUT);
    else if (WIFSIGNALED(status))
        snprintf(r->message, sizeof r->message, "进程被信号 %d（%s）终止", WTERMSIG(status), strsignal(WTERMSIG(status)));
    else
        snprintf(r->message, sizeof r->message, "进程退出码 %d，没有结果", WEXITSTATUS(status));
    return 0;
}

static void write_ppm(const char *dir, const char *name, const char *kind, const unsigned char *rgba)
{
    char path[PATH_MAX];
    FILE *f;
    snprintf(path, sizeof path, "%s/%s-%s.ppm", dir, name, kind);
    f = fopen(path, "wb");
    if (!f) {
        perror(path);
        return;
    }
    fprintf(f, "P6\n%d %d\n255\n", W, H);
    for (int y = H - 1; y >= 0; y--)                         /* GL 的原点在左下 */
        for (int x = 0; x < W; x++)
            fwrite(rgba + (y * W + x) * 4, 1, 3, f);
    fclose(f);
}

/* 超出容差的像素比例（%）；diff 写成放大的差值图 */
static double compare(const unsigned char *a, const unsigned char *b, unsigned char *diff, int *worst)
{
    int bad = 0;
    *worst = 0;
    for (int i = 0; i < W * H; i++) {
        int most = 0;
        for (int c = 0; c < 4; c++) {
            int d = abs(a[i * 4 + c] - b[i * 4 + c]);
            if (d > most)
                most = d;
            diff[i * 4 + c] = (unsigned char)(d * 4 > 255 ? 255 : d * 4);
        }
        bad += most > CHANNEL_TOLERANCE;
        if (most > *worst)
            *worst = most;
    }
    return 100.0 * bad / (W * H);
}

/* 参考图不能是空白（否则两边都没画也算一致）：至少 5% 的像素与左下角的背景不同 */
static int drew_something(const unsigned char *p)
{
    int n = 0;
    for (int i = 0; i < W * H; i++)
        n += abs(p[i * 4] - p[0]) + abs(p[i * 4 + 1] - p[1]) + abs(p[i * 4 + 2] - p[2]) > 24;
    return n * 20 >= W * H;
}

static void usage(void)
{
    puts("用法：gl_selftest [选项] [用例名…]\n"
         "  --list        列出用例\n"
         "  --all         连摄像头那条路（iosurface_*）一起跑；这条路卡死过 GPU，先存好别的工作\n"
         "  --frames N    每个用例画 N 帧（默认 3，最多 10000）\n"
         "  --keep-going  GPU 进程崩溃或超时后继续（默认停下）\n"
         "  --trace       打印 GPU 那次发给 Metal 的调用、管线参数和命令缓冲错误（只画 1 帧）\n"
         "  --out 目录    图片存放处（默认 /tmp/refract-gl-selftest）\n"
         "退出码：0 全部通过（已知限制不算），1 有不通过，2 用法或环境错误");
}

int main(int argc, char **argv)
{
    static struct result cpu, gpu;
    static unsigned char diff[W * H * 4];
    const char *dir = "/tmp/refract-gl-selftest";
    int selected[TEST_COUNT] = {0}, named = 0, all = 0, frames = 3, keep_going = 0, trace = 0;
    int passed = 0, failed = 0, limited = 0, stopped = 0;
    char self[PATH_MAX];
    uint32_t size = sizeof self;

    if (argc == 6 && !strcmp(argv[1], "--child")) {
        out_path = argv[5];
        for (int i = 0; i < TEST_COUNT; i++)
            if (!strcmp(TESTS[i].name, argv[2]))
                run_child(&TESTS[i], !strcmp(argv[3], "gpu"), atoi(argv[4]));
        return 2;
    }
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--list")) {
            for (int t = 0; t < TEST_COUNT; t++)
                printf("%-22s %s%s\n", TESTS[t].name, TESTS[t].what, TESTS[t].flags & KNOWN ? "［已知限制］" : TESTS[t].flags & CAMERA ? "［--all］" : TESTS[t].flags & SPLIT ? "［点名才跑］" : "");
            return 0;
        } else if (!strcmp(argv[i], "--all")) {
            all = 1;
        } else if (!strcmp(argv[i], "--keep-going")) {
            keep_going = 1;
        } else if (!strcmp(argv[i], "--trace")) {
            setenv("GL_SELFTEST_TRACE", "1", 1);
            trace = 1;
        } else if (!strcmp(argv[i], "--frames") && i + 1 < argc) {
            frames = atoi(argv[++i]);
        } else if (!strcmp(argv[i], "--out") && i + 1 < argc) {
            dir = argv[++i];
        } else {
            int found = 0;
            for (int t = 0; t < TEST_COUNT; t++)
                if (!strcmp(TESTS[t].name, argv[i]))
                    selected[t] = found = named = 1;
            if (!found) {
                usage();
                return 2;
            }
        }
    }
    if (trace)
        frames = 1;
    if (frames < 1 || frames > 10000) {
        usage();
        return 2;
    }
    if (_NSGetExecutablePath(self, &size) != 0 || (mkdir(dir, 0755) != 0 && errno != EEXIST)) {
        perror(dir);
        return 2;
    }

    for (int t = 0; t < TEST_COUNT && !stopped; t++) {
        const struct test *test = &TESTS[t];
        char path[PATH_MAX];
        int have_cpu, have_gpu, status, worst = 0;
        double bad = 0;

        if (named ? !selected[t] : (test->flags & SPLIT) || ((test->flags & CAMERA) && !all))
            continue;
        printf("%-22s ", test->name);
        fflush(stdout);
        snprintf(path, sizeof path, "%s/%s-cpu.result", dir, test->name);
        have_cpu = load(path, spawn(self, test->name, 0, frames, path), &cpu);
        unlink(path);
        snprintf(path, sizeof path, "%s/%s-gpu.result", dir, test->name);
        status = spawn(self, test->name, 1, frames, path);
        have_gpu = load(path, status, &gpu);
        if (trace)
            printf("\n%-22s ", "");
        unlink(path);

        if (have_cpu)
            write_ppm(dir, test->name, "cpu", cpu.pixels);
        if (have_gpu)
            write_ppm(dir, test->name, "gpu", gpu.pixels);
        if (have_cpu && have_gpu) {
            bad = compare(cpu.pixels, gpu.pixels, diff, &worst);
            write_ppm(dir, test->name, "diff", diff);
        }
        if (have_cpu && have_gpu && drew_something(cpu.pixels) && bad <= test->allowed) {
            printf("通过      差异 %.2f%%，最大 %d\n", bad, worst);
            passed++;
            continue;
        }
        if (test->flags & KNOWN && have_cpu && have_gpu) {
            printf("已知限制  差异 %.2f%%，最大 %d（%s）\n", bad, worst, test->what);
            limited++;
            continue;
        }
        failed++;
        if (!have_gpu)
            printf("不通过    GPU：%s%s%s\n", gpu.message, have_cpu ? "" : "；软件渲染：", have_cpu ? "" : cpu.message);
        else if (!have_cpu)
            printf("没有参考  软件渲染：%s（GPU 画出来了，看图）\n", cpu.message);
        else if (!drew_something(cpu.pixels))
            printf("没有参考  软件渲染的画面几乎是空白\n");
        else
            printf("不通过    差异 %.2f%%（允许 %.0f%%），最大 %d（%s）\n", bad, test->allowed, worst, test->what);
        if (WIFSIGNALED(status) && !keep_going) {
            printf("\nGPU 进程异常终止，停下。继续跑其余用例加 --keep-going。\n");
            stopped = 1;
        }
    }
    printf("\n通过 %d，不通过 %d，已知限制 %d。图片在 %s（*-cpu / *-gpu / *-diff.ppm）\n", passed, failed, limited, dir);
    if (gpu.renderer[0])
        printf("GPU 渲染器：%s\n", gpu.renderer);
    if (failed || limited)
        puts("相关日志：log show --last 10m --predicate 'eventMessage CONTAINS \"command buffer completion error\"'");
    return failed ? 1 : 0;
}
