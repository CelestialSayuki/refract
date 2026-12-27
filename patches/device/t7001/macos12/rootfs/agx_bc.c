/* A8X 没有 BC（S3TC/RGTC）纹理压缩，但 macOS 的 OpenGL 渲染器照样把 GL_EXT_texture_compression_s3tc、_rgtc 报给程序，
 * 程序一用就在 Metal 的描述符校验里 abort（invalid pixelFormat 134）。这里建纹理时换成不压缩的格式，上传时在 CPU 上解码。
 * 由 agx_shim.c 直接 #include。渲染器还要从 Metal 问 BC 的块大小，iPadOS 的 Metal 对 A8X 答 0，那边由 gl_window_shim.m 补上
 * （不补的话渲染器按 0 分配暂存缓冲，拷贝时写出界）。
 *
 * 画面与原格式一致，代价是显存：BC1 占 8 倍，BC2/BC3 4 倍，BC4/BC5 2 倍。
 * 上传有两条路：纹理的 replaceRegion:，和编码器的 copyFromBuffer:…toTexture:（像素缓冲对象）。后者在编码那一刻就要读缓冲内容，
 * 而 glBufferSubData 是由 GPU 从暂存缓冲拷进去的，这时多半还没执行：记下没执行完的缓冲间拷贝，读的时候叠上去（见 bc_read_pending）。
 * 内容由 GPU 算出来、这时还没算完的，读到的是旧内容。glReadPixels 读进缓冲再当压缩数据上传是对的（上机验证过）。
 * 读回（glGetCompressedTexImage）：重新压缩得不到原来的数据，所以 OpenGL 程序上传时留一份原来的块（占解码后的 1/8–1/2，平时没人碰，
 * 可以换出），读回时拷出去；没有留的（例如从没上传过）填 0，不把没初始化的内存交给程序。
 * BC6H/BC7 不管，OpenGL 4.1 没有报它们。
 */
typedef struct { uint64_t x, y, z; } bc_point;
typedef struct { bc_point origin; mtl_size size; } bc_region;
typedef struct bc_format_s { uint16_t from, to; uint8_t block, pixel; } bc_format;     /* 每块、每像素的字节数 */
static const bc_format BC_FORMATS[] = {
    {130, 70, 8, 4}, {131, 71, 8, 4}, {132, 70, 16, 4}, {133, 71, 16, 4}, {134, 70, 16, 4}, {135, 71, 16, 4},
    {140, 10, 8, 1}, {141, 12, 8, 1}, {142, 30, 16, 2}, {143, 32, 16, 2},
};
typedef struct { uint64_t location, length; } bc_range;
static char bc_key;

static const bc_format *bc_find(uint64_t format)
{
    for (unsigned i = 0; i < sizeof BC_FORMATS / sizeof *BC_FORMATS; i++)
        if (BC_FORMATS[i].from == format)
            return &BC_FORMATS[i];
    return 0;
}

/* 记在纹理上的是 BC_FORMATS 里的地址，关联时不 retain */
static const bc_format *bc_of(id texture) { return texture ? (const bc_format *)objc_getAssociatedObject(texture, &bc_key) : 0; }
static id bc_mark(id texture, const bc_format *f)
{
    if (texture && f)
        objc_setAssociatedObject(texture, &bc_key, (id)f, OBJC_ASSOCIATION_ASSIGN);
    return texture;
}

static void bc_colors(const uint8_t *b, uint8_t out[16][4], int punch_through)
{
    unsigned c0 = b[0] | b[1] << 8, c1 = b[2] | b[3] << 8, bits = b[4] | b[5] << 8 | b[6] << 16 | (unsigned)b[7] << 24;
    uint8_t p[4][4];
    for (int i = 0; i < 2; i++) {
        unsigned c = i ? c1 : c0, r = c >> 11, g = c >> 5 & 63, a = c & 31;
        p[i][0] = r << 3 | r >> 2;
        p[i][1] = g << 2 | g >> 4;
        p[i][2] = a << 3 | a >> 2;
        p[i][3] = 255;
    }
    for (int k = 0; k < 4; k++) {
        if (c0 > c1 || !punch_through) {
            p[2][k] = (2 * p[0][k] + p[1][k] + 1) / 3;
            p[3][k] = (p[0][k] + 2 * p[1][k] + 1) / 3;
        } else {
            p[2][k] = (p[0][k] + p[1][k]) / 2;
            p[3][k] = 0;
        }
    }
    for (int i = 0; i < 16; i++)
        memcpy(out[i], p[bits >> 2 * i & 3], 4);
}

/* BC3 的 alpha、BC4、BC5 的每个分量：两个端点加 3 位索引 */
static void bc_ramp(const uint8_t *b, uint8_t *out, unsigned step, int is_signed)
{
    int e0 = is_signed ? (int8_t)b[0] : b[0], e1 = is_signed ? (int8_t)b[1] : b[1], v[8];
    int steps = e0 > e1 ? 7 : 5;                          /* 用原值比：-128 与 -127 数值相同，但算两种 */
    if (is_signed) {
        e0 = e0 < -127 ? -127 : e0;
        e1 = e1 < -127 ? -127 : e1;
    }
    v[0] = e0;
    v[1] = e1;
    for (int i = 1; i < steps; i++) {
        int n = (steps - i) * e0 + i * e1;
        v[i + 1] = (n + (n < 0 ? -steps / 2 : steps / 2)) / steps;
    }
    if (steps == 5) {
        v[6] = is_signed ? -127 : 0;
        v[7] = is_signed ? 127 : 255;
    }
    uint64_t bits = 0;
    for (int i = 0; i < 6; i++)
        bits |= (uint64_t)b[2 + i] << 8 * i;
    for (int i = 0; i < 16; i++)
        out[i * step] = (uint8_t)v[bits >> 3 * i & 7];
}

static void bc_block(const bc_format *f, const uint8_t *b, uint8_t out[16][4])
{
    uint8_t flat[32];
    switch (f->from) {
    case 130: case 131:
        bc_colors(b, out, 1);
        break;
    case 132: case 133:
        bc_colors(b + 8, out, 0);
        for (int i = 0; i < 16; i++)
            out[i][3] = (b[i / 2] >> 4 * (i & 1) & 15) * 17;
        break;
    case 134: case 135:
        bc_colors(b + 8, out, 0);
        bc_ramp(b, &out[0][3], 4, 0);
        break;
    default:
        bc_ramp(b, flat, f->pixel, f->from & 1);
        if (f->pixel == 2)
            bc_ramp(b + 8, flat + 1, 2, f->from & 1);
        for (int i = 0; i < 16; i++)
            memcpy(out[i], flat + i * f->pixel, f->pixel);
    }
}

/* w、h 是像素；最后不足 4 的行列照样各占一整块 */
static void bc_decode(const bc_format *f, const uint8_t *in, uint64_t row, uint64_t w, uint64_t h, uint8_t *out)
{
    for (uint64_t y = 0; y < h; y += 4)
        for (uint64_t x = 0; x < w; x += 4) {
            uint8_t px[16][4];
            bc_block(f, in + y / 4 * row + x / 4 * f->block, px);
            for (unsigned j = 0; j < 4 && y + j < h; j++)
                for (unsigned i = 0; i < 4 && x + i < w; i++)
                    memcpy(out + ((y + j) * w + x + i) * f->pixel, px[j * 4 + i], f->pixel);
        }
}

static uint64_t bc_get(id object, const char *name) { return ((uint64_t (*)(id, SEL))objc_msgSend)(object, sel_registerName(name)); }

/* 调用方给的尺寸可能按块取整，超出这一级的部分裁掉 */
static uint64_t bc_clip(id texture, const char *name, uint64_t level, uint64_t origin, uint64_t size)
{
    uint64_t full = bc_get(texture, name) >> level;
    full = full ? full : 1;
    return origin >= full ? 0 : size < full - origin ? size : full - origin;
}

/* 返回解码后的数据（malloc），z 层连着放；*w、*h 改成裁剪后的 */
static uint8_t *bc_unpack(const bc_format *f, id texture, uint64_t level, bc_point origin, uint64_t *w, uint64_t *h, uint64_t depth,
                          const uint8_t *in, uint64_t row, uint64_t image)
{
    *w = bc_clip(texture, "width", level, origin.x, *w);
    *h = bc_clip(texture, "height", level, origin.y, *h);
    uint64_t plane = *w * *h * f->pixel;
    uint8_t *out = plane && depth ? malloc(plane * depth) : 0;
    if (!row)
        row = (*w + 3) / 4 * f->block;
    for (uint64_t z = 0; out && z < depth; z++)
        bc_decode(f, in + z * image, row, *w, *h, out + z * plane);
    return out;
}

static id bc_upload_buffer(id texture, const uint8_t *data, uint64_t length)           /* +1 */
{
    id device = ((id (*)(id, SEL))objc_msgSend)(texture, sel_registerName("device"));
    return ((id (*)(id, SEL, const void *, uint64_t, uint64_t))objc_msgSend)
        (device, sel_registerName("newBufferWithBytes:length:options:"), data, length, 0);
}

/* ---- 还没执行完的缓冲间拷贝 ----
 * 只在 GL 渲染器问过 refractDecodesBC 之后才记（bc_tracking），别的 Metal 程序不受影响。命令缓冲没完成时，暂存缓冲里的内容
 * 必定还在（GPU 要读）；完成之后目标缓冲里已是新内容，这条就作废。 */
#define BC_PENDING 512
static struct { id buffer, target, from; uint64_t from_offset, offset, length; } bc_pending[BC_PENDING];
static unsigned bc_first, bc_count;                       /* 环形，从旧到新 */
static int bc_tracking;
static os_unfair_lock bc_lock = OS_UNFAIR_LOCK_INIT;
static IMP bc_buffer_copy_orig;

static id bc_retain(id object) { return ((id (*)(id, SEL))objc_msgSend)(object, sel_registerName("retain")); }
static void bc_release(id object) { ((void (*)(id, SEL))objc_msgSend)(object, sel_registerName("release")); }
static const uint8_t *bc_contents(id buffer) { return ((const uint8_t *(*)(id, SEL))objc_msgSend)(buffer, sel_registerName("contents")); }
static int bc_done(unsigned i) { return bc_get(bc_pending[i].buffer, "status") >= 4; }        /* Completed / Error */

/* 取下队首已执行完的（full 时至少腾出一格），放到 drop 里，返回条数。持锁调用；释放可能回到驱动里，由调用方在锁外做 */
static unsigned bc_sweep(id drop[BC_PENDING][3], int full)
{
    unsigned n = 0;
    while (bc_count && ((full && bc_count == BC_PENDING) || bc_done(bc_first))) {
        drop[n][0] = bc_pending[bc_first].buffer;
        drop[n][1] = bc_pending[bc_first].target;
        drop[n++][2] = bc_pending[bc_first].from;
        bc_first = (bc_first + 1) % BC_PENDING;
        bc_count--;
    }
    return n;
}

static void bc_drop(id drop[BC_PENDING][3], unsigned n)
{
    for (unsigned i = 0; i < n; i++)
        for (int k = 0; k < 3; k++)
            bc_release(drop[i][k]);
}

static void bc_buffer_copy(id self, SEL cmd, id from, uint64_t from_offset, id target, uint64_t offset, uint64_t length)
{
    if (bc_tracking && from && target && length) {
        id drop[BC_PENDING][3];
        id buffer = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("commandBuffer"));
        os_unfair_lock_lock(&bc_lock);
        unsigned dropped = bc_sweep(drop, 1);
        int fresh = buffer && (!bc_count || bc_pending[(bc_first + bc_count - 1) % BC_PENDING].buffer != buffer);
        if (buffer) {
            unsigned i = (bc_first + bc_count++) % BC_PENDING;
            bc_pending[i].buffer = bc_retain(buffer);
            bc_pending[i].target = bc_retain(target);
            bc_pending[i].from = bc_retain(from);
            bc_pending[i].from_offset = from_offset;
            bc_pending[i].offset = offset;
            bc_pending[i].length = length;
        }
        os_unfair_lock_unlock(&bc_lock);
        bc_drop(drop, dropped);
        if (fresh)                                        /* 之后不再有拷贝时也要放掉，否则删了的缓冲一直占着内存 */
            ((void (*)(id, SEL, void (^)(id)))objc_msgSend)(buffer, sel_registerName("addCompletedHandler:"), ^(id done) {
                (void)done;
                id old[BC_PENDING][3];
                os_unfair_lock_lock(&bc_lock);
                unsigned n = bc_sweep(old, 0);
                os_unfair_lock_unlock(&bc_lock);
                bc_drop(old, n);
            });
    }
    ((void (*)(id, SEL, id, uint64_t, id, uint64_t, uint64_t))bc_buffer_copy_orig)(self, cmd, from, from_offset, target, offset, length);
}

/* 前 limit 条拷贝执行完之后，buffer 的 [offset, offset + length) 会是什么。持锁调用；读不到（GPU 专用）返回 0 */
static int bc_resolve(id buffer, uint64_t offset, uint64_t length, uint8_t *out, unsigned limit, int depth)
{
    const uint8_t *now = bc_contents(buffer);
    if (now)
        memcpy(out, now + offset, length);
    int known = now != 0;
    for (unsigned n = 0; n < limit; n++) {
        unsigned i = (bc_first + n) % BC_PENDING;
        if (bc_pending[i].target != buffer)
            continue;
        uint64_t a = bc_pending[i].offset > offset ? bc_pending[i].offset : offset;
        uint64_t end = bc_pending[i].offset + bc_pending[i].length, b = end < offset + length ? end : offset + length;
        if (a >= b)
            continue;
        if (now && bc_done(i)) {                          /* 可能是上面 memcpy 之后才执行完的：这一段重读 */
            memcpy(out + (a - offset), now + a, b - a);
            continue;
        }
        if (depth > 8 || !bc_resolve(bc_pending[i].from, bc_pending[i].from_offset + (a - bc_pending[i].offset), b - a, out + (a - offset),
                                     n, depth + 1))
            return 0;
        known |= a == offset && b == offset + length;
    }
    return known;
}

/* 缓冲里这一段在 GPU 执行到这里时的内容（malloc），读不到返回 0 */
static uint8_t *bc_read_pending(id buffer, uint64_t offset, uint64_t length)
{
    uint64_t size = bc_get(buffer, "length");
    if (offset >= size)
        return 0;
    uint8_t *out = calloc(1, length);                     /* 最后一行可以不满，多出来的当 0 */
    if (!out)
        return 0;
    os_unfair_lock_lock(&bc_lock);
    int ok = bc_resolve(buffer, offset, length < size - offset ? length : size - offset, out, bc_count, 0);
    os_unfair_lock_unlock(&bc_lock);
    if (!ok) {
        free(out);
        return 0;
    }
    return out;
}

/* ---- 原来的压缩块 ----
 * 挂在最底层的纹理上：NSMutableDictionary {级 | 层 << 8: NSMutableData（这一级全部的块，z 层连着放）} */
typedef struct { uint8_t *data; uint64_t line, plane, rows, depth; } bc_blocks;
static char bc_blocks_key;

/* 持锁调用。create 为 0 且没有留过时 data 为 0 */
static bc_blocks bc_kept(id texture, const bc_format *f, uint64_t level, uint64_t slice, int create)
{
    for (id parent; (parent = ((id (*)(id, SEL))objc_msgSend)(texture, sel_registerName("parentTexture"))); texture = parent) {
        level += bc_get(texture, "parentRelativeLevel");
        slice += bc_get(texture, "parentRelativeSlice");
    }
    uint64_t w = bc_get(texture, "width") >> level, h = bc_get(texture, "height") >> level, d = bc_get(texture, "depth") >> level;
    bc_blocks b = {0, ((w ? w : 1) + 3) / 4 * f->block, 0, ((h ? h : 1) + 3) / 4, d ? d : 1};
    b.plane = b.line * b.rows;
    id kept = objc_getAssociatedObject(texture, &bc_blocks_key);
    if (!kept && create) {
        kept = ((id (*)(id, SEL))objc_msgSend)((id)objc_getClass("NSMutableDictionary"), sel_registerName("dictionary"));
        objc_setAssociatedObject(texture, &bc_blocks_key, kept, OBJC_ASSOCIATION_RETAIN);
    }
    if (!kept)
        return b;
    id key = ((id (*)(id, SEL, uint64_t))objc_msgSend)((id)objc_getClass("NSNumber"), sel_registerName("numberWithUnsignedLongLong:"),
                                                       level | slice << 8);
    id data = ((id (*)(id, SEL, id))objc_msgSend)(kept, sel_registerName("objectForKey:"), key);
    if (!data && create) {
        data = ((id (*)(id, SEL, uint64_t))objc_msgSend)((id)objc_getClass("NSMutableData"), sel_registerName("dataWithLength:"),
                                                        b.plane * b.depth);
        if (data)
            ((void (*)(id, SEL, id, id))objc_msgSend)(kept, sel_registerName("setObject:forKey:"), data, key);
    }
    b.data = data ? ((uint8_t *(*)(id, SEL))objc_msgSend)(data, sel_registerName("mutableBytes")) : 0;
    return b;
}

/* 在 [origin, size) 这一块与 bytes 之间逐行拷贝；超出这一级的裁掉。each(块内地址, 对方的偏移, 字节数) */
static void bc_rows(const bc_blocks *b, const bc_format *f, bc_point origin, mtl_size size, uint64_t row, uint64_t image,
                    void (^each)(uint8_t *block, uint64_t offset, uint64_t length))
{
    uint64_t at = origin.x / 4 * f->block, y0 = origin.y / 4, line = (size.width + 3) / 4 * f->block, rows = (size.height + 3) / 4;
    if (!row)
        row = line;
    if (!b->data || at >= b->line)
        return;
    if (line > b->line - at)
        line = b->line - at;
    for (uint64_t z = 0; z < size.depth && origin.z + z < b->depth; z++)
        for (uint64_t y = 0; y < rows && y0 + y < b->rows; y++)
            each(b->data + (origin.z + z) * b->plane + (y0 + y) * b->line + at, z * image + y * row, line);
}

static void bc_keep(const bc_format *f, id texture, uint64_t level, uint64_t slice, bc_point origin, mtl_size size, const uint8_t *in,
                    uint64_t row, uint64_t image)
{
    if (!bc_tracking)
        return;
    os_unfair_lock_lock(&bc_lock);
    bc_blocks b = bc_kept(texture, f, level, slice, 1);
    bc_rows(&b, f, origin, size, row, image, ^(uint8_t *block, uint64_t offset, uint64_t length) { memcpy(block, in + offset, length); });
    os_unfair_lock_unlock(&bc_lock);
}

static IMP bc_copy_orig, bc_copy_options_orig, bc_read_orig, bc_read_options_orig, bc_replace_orig, bc_replace_slice_orig;
static IMP bc_view_orig, bc_view_range_orig, bc_view_swizzle_orig;
typedef struct { uint8_t red, green, blue, alpha; } bc_swizzle;

static int bc_copy(id self, IMP orig, SEL cmd, id buffer, uint64_t offset, uint64_t row, uint64_t image, mtl_size size, id texture,
                   uint64_t slice, uint64_t level, bc_point origin, const uint64_t *options)
{
    const bc_format *f = bc_of(texture);
    if (!f)
        return 0;
    uint64_t w = size.width, h = size.height;
    uint64_t line = row ? row : (w + 3) / 4 * f->block, plane_in = (h + 3) / 4 * line;
    uint8_t *in = size.depth ? bc_read_pending(buffer, offset, (size.depth - 1) * image + plane_in) : 0;
    if (in)
        bc_keep(f, texture, level, slice, origin, size, in, line, image);
    uint8_t *out = in ? bc_unpack(f, texture, level, origin, &w, &h, size.depth, in, line, image) : 0;
    free(in);
    if (!out)
        return 1;                                         /* GPU 专用的缓冲读不到：这块留着原内容，总比 abort 好 */
    uint64_t plane = w * h * f->pixel;
    id staging = bc_upload_buffer(texture, out, plane * size.depth);
    free(out);
    size.width = w;
    size.height = h;
    if (options)
        ((void (*)(id, SEL, id, uint64_t, uint64_t, uint64_t, mtl_size, id, uint64_t, uint64_t, bc_point, uint64_t))orig)
            (self, cmd, staging, 0, w * f->pixel, plane, size, texture, slice, level, origin, *options);
    else
        ((void (*)(id, SEL, id, uint64_t, uint64_t, uint64_t, mtl_size, id, uint64_t, uint64_t, bc_point))orig)
            (self, cmd, staging, 0, w * f->pixel, plane, size, texture, slice, level, origin);
    /* 渲染器的命令缓冲不 retain 资源（autorelease 的话会提前释放，整个命令缓冲报 Invalid Resource 作废）：执行完再放 */
    id commands = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("commandBuffer"));
    ((void (*)(id, SEL, void (^)(id)))objc_msgSend)(commands, sel_registerName("addCompletedHandler:"), ^(id done) {
        (void)done;
        bc_release(staging);
    });
    return 1;
}

static void bc_copy_in(id self, SEL cmd, id buffer, uint64_t offset, uint64_t row, uint64_t image, mtl_size size, id texture,
                       uint64_t slice, uint64_t level, bc_point origin)
{
    if (!bc_copy(self, bc_copy_orig, cmd, buffer, offset, row, image, size, texture, slice, level, origin, 0))
        ((void (*)(id, SEL, id, uint64_t, uint64_t, uint64_t, mtl_size, id, uint64_t, uint64_t, bc_point))bc_copy_orig)
            (self, cmd, buffer, offset, row, image, size, texture, slice, level, origin);
}

static void bc_copy_in_options(id self, SEL cmd, id buffer, uint64_t offset, uint64_t row, uint64_t image, mtl_size size, id texture,
                               uint64_t slice, uint64_t level, bc_point origin, uint64_t options)
{
    if (!bc_copy(self, bc_copy_options_orig, cmd, buffer, offset, row, image, size, texture, slice, level, origin, &options))
        ((void (*)(id, SEL, id, uint64_t, uint64_t, uint64_t, mtl_size, id, uint64_t, uint64_t, bc_point, uint64_t))bc_copy_options_orig)
            (self, cmd, buffer, offset, row, image, size, texture, slice, level, origin, options);
}

static void bc_blank(id self, const bc_format *f, mtl_size size, id buffer, uint64_t offset, uint64_t row, uint64_t image)
{
    uint64_t line = row ? row : (size.width + 3) / 4 * f->block;
    uint64_t length = (size.depth ? size.depth - 1 : 0) * image + (size.height + 3) / 4 * line, total = bc_get(buffer, "length");
    if (offset < total)
        ((void (*)(id, SEL, id, bc_range, uint8_t))objc_msgSend)(self, sel_registerName("fillBuffer:range:value:"), buffer,
            (bc_range){offset, length < total - offset ? length : total - offset}, 0);
}

/* 把留着的块拷到 buffer（按编码顺序由 GPU 执行）；没有留过返回 0 */
static int bc_return(id self, const bc_format *f, id texture, uint64_t slice, uint64_t level, bc_point origin, mtl_size size, id buffer,
                     uint64_t offset, uint64_t row, uint64_t image)
{
    os_unfair_lock_lock(&bc_lock);
    bc_blocks b = bc_kept(texture, f, level, slice, 0);
    id staging = b.data ? bc_upload_buffer(texture, b.data, b.plane * b.depth) : 0;
    os_unfair_lock_unlock(&bc_lock);
    if (!staging)
        return 0;
    uint64_t total = bc_get(buffer, "length");
    bc_rows(&b, f, origin, size, row, image, ^(uint8_t *block, uint64_t at, uint64_t length) {
        if (offset + at + length <= total)
            ((void (*)(id, SEL, id, uint64_t, id, uint64_t, uint64_t))objc_msgSend)
                (self, SELECTOR("copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:"), staging, (uint64_t)(block - b.data), buffer,
                 offset + at, length);
    });
    id commands = ((id (*)(id, SEL))objc_msgSend)(self, sel_registerName("commandBuffer"));
    ((void (*)(id, SEL, void (^)(id)))objc_msgSend)(commands, sel_registerName("addCompletedHandler:"), ^(id done) {
        (void)done;
        bc_release(staging);
    });
    return 1;
}

/* 纹理间拷贝（渲染器重建纹理、glCopyImageSubData）：留着的块跟着走 */
static IMP bc_texture_copy_orig, bc_texture_copy_options_orig;
static void bc_follow(id from, uint64_t from_slice, uint64_t from_level, bc_point from_origin, mtl_size size, id to, uint64_t slice,
                      uint64_t level, bc_point origin)
{
    const bc_format *f = bc_of(from), *g = bc_of(to);
    if (!bc_tracking || !f || !g || f->block != g->block)
        return;
    os_unfair_lock_lock(&bc_lock);
    bc_blocks a = bc_kept(from, f, from_level, from_slice, 0);
    if (a.data) {
        bc_blocks b = bc_kept(to, g, level, slice, 1);
        uint64_t line = (size.width + 3) / 4 * f->block, plane = (size.height + 3) / 4 * line;
        uint8_t *middle = calloc(size.depth ? size.depth : 1, plane ? plane : 1);
        if (middle) {
            bc_rows(&a, f, from_origin, size, line, plane, ^(uint8_t *block, uint64_t at, uint64_t length) { memcpy(middle + at, block, length); });
            bc_rows(&b, g, origin, size, line, plane, ^(uint8_t *block, uint64_t at, uint64_t length) { memcpy(block, middle + at, length); });
        }
        free(middle);
    }
    os_unfair_lock_unlock(&bc_lock);
}

static void bc_texture_copy(id self, SEL cmd, id from, uint64_t from_slice, uint64_t from_level, bc_point from_origin, mtl_size size, id to,
                            uint64_t slice, uint64_t level, bc_point origin)
{
    bc_follow(from, from_slice, from_level, from_origin, size, to, slice, level, origin);
    ((void (*)(id, SEL, id, uint64_t, uint64_t, bc_point, mtl_size, id, uint64_t, uint64_t, bc_point))bc_texture_copy_orig)
        (self, cmd, from, from_slice, from_level, from_origin, size, to, slice, level, origin);
}

static void bc_texture_copy_options(id self, SEL cmd, id from, uint64_t from_slice, uint64_t from_level, bc_point from_origin, mtl_size size,
                                    id to, uint64_t slice, uint64_t level, bc_point origin, uint64_t options)
{
    bc_follow(from, from_slice, from_level, from_origin, size, to, slice, level, origin);
    ((void (*)(id, SEL, id, uint64_t, uint64_t, bc_point, mtl_size, id, uint64_t, uint64_t, bc_point, uint64_t))bc_texture_copy_options_orig)
        (self, cmd, from, from_slice, from_level, from_origin, size, to, slice, level, origin, options);
}

static void bc_copy_out(id self, SEL cmd, id texture, uint64_t slice, uint64_t level, bc_point origin, mtl_size size, id buffer,
                        uint64_t offset, uint64_t row, uint64_t image)
{
    const bc_format *f = bc_of(texture);
    if (f) {
        if (!bc_return(self, f, texture, slice, level, origin, size, buffer, offset, row, image))
            bc_blank(self, f, size, buffer, offset, row, image);
    } else
        ((void (*)(id, SEL, id, uint64_t, uint64_t, bc_point, mtl_size, id, uint64_t, uint64_t, uint64_t))bc_read_orig)
            (self, cmd, texture, slice, level, origin, size, buffer, offset, row, image);
}

static void bc_copy_out_options(id self, SEL cmd, id texture, uint64_t slice, uint64_t level, bc_point origin, mtl_size size, id buffer,
                                uint64_t offset, uint64_t row, uint64_t image, uint64_t options)
{
    const bc_format *f = bc_of(texture);
    if (f) {
        if (!bc_return(self, f, texture, slice, level, origin, size, buffer, offset, row, image))
            bc_blank(self, f, size, buffer, offset, row, image);
    } else
        ((void (*)(id, SEL, id, uint64_t, uint64_t, bc_point, mtl_size, id, uint64_t, uint64_t, uint64_t, uint64_t))bc_read_options_orig)
            (self, cmd, texture, slice, level, origin, size, buffer, offset, row, image, options);
}

static void bc_replace(id self, SEL cmd, bc_region region, uint64_t level, const void *bytes, uint64_t row)
{
    const bc_format *f = bc_of(self);
    if (f)
        bc_keep(f, self, level, 0, region.origin, region.size, bytes, row, 0);
    uint8_t *out = f ? bc_unpack(f, self, level, region.origin, &region.size.width, &region.size.height, 1, bytes, row, 0) : 0;
    if (!f || out)
        ((void (*)(id, SEL, bc_region, uint64_t, const void *, uint64_t))bc_replace_orig)
            (self, cmd, region, level, f ? out : bytes, f ? region.size.width * f->pixel : row);
    free(out);
}

static void bc_replace_slice(id self, SEL cmd, bc_region region, uint64_t level, uint64_t slice, const void *bytes, uint64_t row, uint64_t image)
{
    const bc_format *f = bc_of(self);
    if (f)
        bc_keep(f, self, level, slice, region.origin, region.size, bytes, row, image);
    uint8_t *out = f ? bc_unpack(f, self, level, region.origin, &region.size.width, &region.size.height, region.size.depth, bytes, row, image) : 0;
    if (!f || out)
        ((void (*)(id, SEL, bc_region, uint64_t, uint64_t, const void *, uint64_t, uint64_t))bc_replace_slice_orig)
            (self, cmd, region, level, slice, f ? out : bytes, f ? region.size.width * f->pixel : row,
             f ? region.size.width * region.size.height * f->pixel : image);
    free(out);
}

/* 渲染器读回共享的纹理走这里。驱动会给解码后的像素，比调用方按压缩格式留的地方大，写出界：给原来的块，没有就填 0 */
static IMP bc_get_orig, bc_get_slice_orig;
static void bc_bytes(const bc_format *f, id texture, void *bytes, uint64_t row, uint64_t image, bc_region region, uint64_t level, uint64_t slice)
{
    os_unfair_lock_lock(&bc_lock);
    bc_blocks b = bc_kept(texture, f, level, slice, 0);
    int kept = b.data != 0;
    uint8_t none = 0;
    if (!kept)
        b.data = &none;                                   /* 只借它算行，不读 */
    bc_rows(&b, f, region.origin, region.size, row, image, ^(uint8_t *block, uint64_t at, uint64_t length) {
        if (kept)
            memcpy((uint8_t *)bytes + at, block, length);
        else
            memset((uint8_t *)bytes + at, 0, length);
    });
    os_unfair_lock_unlock(&bc_lock);
}

static void bc_get_bytes(id self, SEL cmd, void *bytes, uint64_t row, bc_region region, uint64_t level)
{
    const bc_format *f = bc_of(self);
    if (f)
        bc_bytes(f, self, bytes, row, 0, region, level, 0);
    else
        ((void (*)(id, SEL, void *, uint64_t, bc_region, uint64_t))bc_get_orig)(self, cmd, bytes, row, region, level);
}

static void bc_get_slice(id self, SEL cmd, void *bytes, uint64_t row, uint64_t image, bc_region region, uint64_t level, uint64_t slice)
{
    const bc_format *f = bc_of(self);
    if (f)
        bc_bytes(f, self, bytes, row, image, region, level, slice);
    else
        ((void (*)(id, SEL, void *, uint64_t, uint64_t, bc_region, uint64_t, uint64_t))bc_get_slice_orig)
            (self, cmd, bytes, row, image, region, level, slice);
}

/* 视图：压缩格式之间（线性 ↔ sRGB）的转换跟着换；GL 也会按原格式要视图 */
static uint64_t bc_view_format(uint64_t format, const bc_format **f)
{
    *f = bc_find(format);
    return *f ? (*f)->to : format;
}

static id bc_view(id self, SEL cmd, uint64_t format)
{
    const bc_format *f;
    format = bc_view_format(format, &f);
    return bc_mark(((id (*)(id, SEL, uint64_t))bc_view_orig)(self, cmd, format), f);
}

static id bc_view_range(id self, SEL cmd, uint64_t format, uint64_t type, bc_range levels, bc_range slices)
{
    const bc_format *f;
    format = bc_view_format(format, &f);
    return bc_mark(((id (*)(id, SEL, uint64_t, uint64_t, bc_range, bc_range))bc_view_range_orig)(self, cmd, format, type, levels, slices), f);
}

static id bc_view_swizzle(id self, SEL cmd, uint64_t format, uint64_t type, bc_range levels, bc_range slices, bc_swizzle swizzle)
{
    const bc_format *f;
    format = bc_view_format(format, &f);
    return bc_mark(((id (*)(id, SEL, uint64_t, uint64_t, bc_range, bc_range, bc_swizzle))bc_view_swizzle_orig)
                       (self, cmd, format, type, levels, slices, swizzle), f);
}

/* 建纹理前调：是 BC 就返回改过格式的描述符副本（+1），*f 是原格式 */
static id bc_descriptor(id desc, const bc_format **f)
{
    *f = desc ? bc_find(bc_get(desc, "pixelFormat")) : 0;
    if (!*f)
        return 0;
    id copy = ((id (*)(id, SEL))objc_msgSend)(desc, sel_registerName("copy"));
    ((void (*)(id, SEL, uint64_t))objc_msgSend)(copy, sel_registerName("setPixelFormat:"), (*f)->to);
    return copy;
}

/* 方法多半定义在父类里：只给本类加一份，父类（别的设备类）不受影响 */
static int bc_override(Class cls, const char *name, IMP imp, IMP *orig)
{
    Method m = class_getInstanceMethod(cls, sel_registerName(name));
    if (!m)
        return 0;
    *orig = method_getImplementation(m);
    class_replaceMethod(cls, method_getName(m), imp, method_getTypeEncoding(m));
    return 1;
}

static int bc_enabled;

/* 设备上的 refractDecodesBC：gl_window_shim.m 在渲染器加载时问一次，问过才开始记缓冲间拷贝 */
static void point_install(void);                          /* agx_shim.c */
static BOOL bc_decodes(id self, SEL cmd)
{
    static pthread_once_t once = PTHREAD_ONCE_INIT;
    pthread_once(&once, point_install);
    bc_tracking = 1;
    return YES;
}

static void bc_install(Class blit, Class texture)
{
    bc_enabled = blit && texture && class_respondsToSelector(blit, sel_registerName("commandBuffer")) &&
        bc_override(blit, "copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:", (IMP)bc_buffer_copy, &bc_buffer_copy_orig) &&
        bc_override(blit, "copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:destinationSlice:"
                          "destinationLevel:destinationOrigin:", (IMP)bc_copy_in, &bc_copy_orig) &&
        bc_override(blit, "copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:destinationSlice:"
                          "destinationLevel:destinationOrigin:options:", (IMP)bc_copy_in_options, &bc_copy_options_orig) &&
        bc_override(blit, "copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:"
                          "destinationBytesPerRow:destinationBytesPerImage:", (IMP)bc_copy_out, &bc_read_orig) &&
        bc_override(blit, "copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:"
                          "destinationBytesPerRow:destinationBytesPerImage:options:", (IMP)bc_copy_out_options, &bc_read_options_orig) &&
        bc_override(blit, "copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toTexture:destinationSlice:destinationLevel:"
                          "destinationOrigin:", (IMP)bc_texture_copy, &bc_texture_copy_orig) &&
        bc_override(blit, "copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toTexture:destinationSlice:destinationLevel:"
                          "destinationOrigin:options:", (IMP)bc_texture_copy_options, &bc_texture_copy_options_orig) &&
        bc_override(texture, "replaceRegion:mipmapLevel:withBytes:bytesPerRow:", (IMP)bc_replace, &bc_replace_orig) &&
        bc_override(texture, "replaceRegion:mipmapLevel:slice:withBytes:bytesPerRow:bytesPerImage:", (IMP)bc_replace_slice, &bc_replace_slice_orig) &&
        bc_override(texture, "getBytes:bytesPerRow:fromRegion:mipmapLevel:", (IMP)bc_get_bytes, &bc_get_orig) &&
        bc_override(texture, "getBytes:bytesPerRow:bytesPerImage:fromRegion:mipmapLevel:slice:", (IMP)bc_get_slice, &bc_get_slice_orig) &&
        bc_override(texture, "newTextureViewWithPixelFormat:", (IMP)bc_view, &bc_view_orig) &&
        bc_override(texture, "newTextureViewWithPixelFormat:textureType:levels:slices:", (IMP)bc_view_range, &bc_view_range_orig) &&
        bc_override(texture, "newTextureViewWithPixelFormat:textureType:levels:slices:swizzle:", (IMP)bc_view_swizzle, &bc_view_swizzle_orig);
}
