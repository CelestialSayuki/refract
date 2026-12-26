"""单个 Mach-O 动态库 / bundle（不在 DSC 里的）里的 LSE、CAS、SWP、LDAPR 改成原生指令：指令换成跳到新段 __DETOURS 的跳转，
那里是 lse_tramp 生成的 LDXR/STXR 循环（与 DSC 同一套生成器和寄存器活跃分析）；LDAPR 原地换成更严格的 LDAR。

磁盘上的二进制不经过 lse_tramp，陷入内核模拟一条约 450 ns。多数程序里这点无所谓，AppleMetalOpenGLRenderer 例外：引用计数
（GLDObject::retain、GLRResource::incrementBusy 等，共 10 处 ldadd）每次绘制都要走很多遍，实测占 OpenGL 游戏主线程约 10%。

__DETOURS 插在 __LINKEDIT 前面：地址、文件偏移、加载命令都是，__LINKEDIT 整个往后挪。这样映像中间没有空洞，__LINKEDIT 仍是最后
一段，签名可以随便变长；它前面各段的序号不变，dyld 的绑定、重定位信息不用改。指向 __LINKEDIT 里面的文件偏移都要跟着挪。
（放在 __LINKEDIT 后面留空洞的写法，macOS 27 的 dyld 偶尔 mmap 失败；12.6 的没问题。）
"""
import struct

from patches.device.t7001.macos12.impl.rootfs import lse_tramp as L
from patches.lib.epitaxy import isa

SEGMENT = b"__DETOURS"
PAGE = 0x4000
LC_SEGMENT_64, LC_CODE_SIGNATURE = 0x19, 0x1D
# 加载命令里指向 __LINKEDIT 的文件偏移：LC_SYMTAB、LC_DYSYMTAB、LC_DYLD_INFO(_ONLY)，以及 linkedit_data_command 一类
OFFSETS = {0x2: (8, 16), 0xB: (32, 40, 48, 56, 64, 72), 0x22: (8, 16, 24, 32, 40), 0x80000022: (8, 16, 24, 32, 40),
           **{c: (8,) for c in (0x1E, 0x26, 0x29, 0x2B, 0x2E, 0x80000033, 0x80000034)}}


def _is_lse(w):
    return w & 0x3F200C00 == 0x38200000 or w & 0x3FA07C00 == 0x08A07C00 or w & 0xBFA07C00 == 0x08207C00


class _Code:
    """lse_tramp 分析代码时要的读取接口。"""
    def __init__(self, data, sections):
        self.data, self.sections = data, sections

    def read(self, va, n):
        for start, size, off in self.sections:
            if start <= va and va + n <= start + size:
                return bytes(self.data[off + va - start:off + va - start + n])
        return None

    def word(self, va):
        raw = self.read(va, 4)
        return raw and struct.unpack("<I", raw)[0]


def convert(source):
    """返回 (新内容, 改掉的条数, 没法改的条数)；要先去掉签名。没有这类指令时原样返回。"""
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
    data = bytearray(source)
    if struct.unpack_from("<II", data) != (0xFEEDFACF, 0x100000C):
        raise ValueError("要 arm64 的薄 Mach-O")
    count, size = struct.unpack_from("<II", data, 16)
    commands, segments, at = [], {}, 32
    for _ in range(count):
        cmd, length = struct.unpack_from("<II", data, at)
        commands.append((cmd, at))
        if cmd == LC_SEGMENT_64:
            segments[bytes(data[at + 8:at + 24]).rstrip(b"\0")] = at
        at += length
    if any(cmd == LC_CODE_SIGNATURE for cmd, _ in commands):
        raise ValueError("先去掉签名")
    if b"__PAGEZERO" in segments:
        raise ValueError("只管动态库和 bundle")
    sections, first = [], len(data)
    for seg in segments.values():
        for i in range(struct.unpack_from("<I", data, seg + 64)[0]):
            s = seg + 72 + 80 * i
            va, n, off = struct.unpack_from("<QQI", data, s + 32)
            if off:
                first = min(first, off)
            if off and struct.unpack_from("<I", data, s + 64)[0] & 0x80000400:
                sections.append((va, n, off))

    def put(va, word):
        start, _, off = next(s for s in sections if s[0] <= va < s[0] + s[1])
        struct.pack_into("<I", data, off + va - start, word)

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    saved = L._c, L._md
    L._c, L._md = _Code(data, sections), md
    try:
        plan, ldar, skipped, length = [], 0, 0, 0
        for start, n, off in sections:
            for i, w in enumerate(struct.unpack_from(f"<{n // 4}I", data, off)):
                va = start + 4 * i
                if w & 0x3FFFFC00 == 0x38BFC000:
                    put(va, w & 0xC00003FF | 0x08DFFC00)
                    ldar += 1
                elif _is_lse(w):
                    found = L.analyse(va)
                    if not found:
                        skipped += 1
                        continue
                    asm = L.gen(found[3], *found[4])
                    plan.append((va, asm, length))
                    length += (4 * len(asm.items) + 15) & ~15
        if not plan:
            return bytes(data), ldar, skipped
        if at + 72 > first:
            raise ValueError("加载命令区放不下新段")
        length = (length + PAGE - 1) & ~(PAGE - 1)
        link = segments[b"__LINKEDIT"]
        base, _, offset, _ = struct.unpack_from("<4Q", data, link + 24)
        if link != max(segments.values()) or base & (PAGE - 1) or offset & (PAGE - 1):
            raise ValueError("__LINKEDIT 不是最后一段，或没有按页对齐")
        blob = bytearray(length)
        for site, asm, o in plan:
            blob[o:o + 4 * len(asm.items)] = struct.pack(f"<{len(asm.items)}I", *asm.words(base + o, site + 4))
            put(site, isa.b(site, base + o))
    finally:
        L._c, L._md = saved
    for cmd, o in commands:
        for field in OFFSETS.get(cmd, ()):
            value = struct.unpack_from("<I", data, o + field)[0]
            if value >= offset:
                struct.pack_into("<I", data, o + field, value + length)
    struct.pack_into("<Q", data, link + 24, base + length)
    struct.pack_into("<Q", data, link + 40, offset + length)
    data[link + 72:at + 72] = data[link:at]                       # 后面的加载命令让出一条的位置
    struct.pack_into("<II16s4Q4I", data, link, LC_SEGMENT_64, 72, SEGMENT, base, length, offset, length, 5, 5, 0, 0)
    struct.pack_into("<II", data, 16, count + 1, size + 72)
    data[offset:offset] = blob
    return bytes(data), len(plan) + ldar, skipped
