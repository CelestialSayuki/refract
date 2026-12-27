"""只有 XML 权限、没有 DER 权限的旧程序照 macOS 启动，权限照常生效。

2021 年之前的 Xcode 签名只写 XML 权限（特殊槽 5），没有 DER（槽 7）。macOS 12 的内核请 amfid 把 XML 转成 DER，照常启动；
iPadOS 15 的 AMFI 直接拒绝（"binary has XML entitlements but no DER slot is present."），execve 之后被杀，
崩溃报告是 namespace EXEC、"Bad Mach-O"。很多还在用的旧版 Mac 程序因此打不开，例如 Geekbench 5.5.1。

转换要的东西 iPadOS 内核里都有，只是没有代码调用：
  - TRANSMUTE（blob, &der, &长度）：取 blob 的 XML，用 MIG 1005（construct_der_entitlements）发给 amfid，用回复的 audit token
    核对对方，把 DER 抄进新分配的内核缓冲，前面加 8 字节 blob 头（0xfade7172、大端长度）。macOS 的 amfid 实现了这个例程。
    失败时不写输出；找不到 amfid 时返回值也是 1，所以看 der 有没有写进去，不看返回值。
  - 建权限对象的函数（0xfffffff005ba31e0）最后一个参数是 1 时表示 DER 是转换来的：对象记下这块缓冲（+0x58、+0x60），
    自己释放时一起放掉（"Releasing transmuted blob"）。解析用的指针指着这块缓冲，不能提前放。

读权限的函数（0xfffffff005ba9628）里，DER 为空时原来跳到报错；改成先请 amfid 转换，拿到就接着走 DER 的正常路径，
拿不到（amfid 没起来、XML 坏了）走"没有任何权限"那条路径：程序能启动，权限当作没有。
这个函数此处以后不再用 x24，用它记住 DER 是不是转换来的。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel

SITE, SITE_WORD = 0xfffffff005ba97cc, 0xB4000208        # cbz x8, <报错>（x8 = DER）
FLAG, FLAG_WORD = 0xfffffff005ba98ac, 0x52800002        # mov w2, #0（不是转换来的）
NONE, NONE_WORD = 0xfffffff005ba9738, 0xAA1403E0        # "没有任何权限"：mov x0, x20
TRANSMUTE, TRANSMUTE_WORD = 0xfffffff005ba5114, 0xD10403FF      # sub sp, sp, #0x100
MESSAGE = (0xfffffff0051eb4fa, b"entitlement validation failed, binary has XML entitlements but no DER slot is present.")
NEW_FLAG = 0x2A1803E2       # mov w2, w24

# x20 = blob；[sp, #0x48] = DER，[sp, #0x40] = 长度（SITE + 4 从这里重新读长度）
CODE = (0xB5000148,         # cbnz x8, 1f
        0xAA1403E0,         # mov x0, x20
        0x910123E1,         # add x1, sp, #0x48
        0x910103E2,         # add x2, sp, #0x40
        (TRANSMUTE, 1),     # bl TRANSMUTE
        0xF94027E8,         # ldr x8, [sp, #0x48]
        0xB4000068,         # cbz x8, 0f
        0x52800038,         # mov w24, #1
        (SITE + 4, 0),      # b SITE + 4
        (NONE, 0),          # 0: b NONE
        0x52800018,         # 1: mov w24, #0
        (SITE + 4, 0))      # b SITE + 4
CAVE_SIZE = 4 * len(CODE)


def _b(pc, target, link):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"跳转超出范围：{pc:#x} → {target:#x}")
    return 0x14000000 | link << 31 | ((delta >> 2) & 0x3FFFFFF)


def apply_words(data, kernel, cave):
    """原地改 bytearray；cave 是 CAVE_SIZE 字节的空闲可执行内存。原指令不符、代码洞不空就拒绝。"""
    for va, old in ((SITE, (SITE_WORD,)), (FLAG, (FLAG_WORD,)), (NONE, (NONE_WORD,)), (TRANSMUTE, (TRANSMUTE_WORD,)),
                    (cave, (0,) * len(CODE))):
        if struct.unpack_from(f"<{len(old)}I", data, kernel.offset(va, 4 * len(old))) != old:
            raise ValueError(f"{va:#x} 原内容不符（内核变了？）")
    words = [_b(cave + 4 * i, *w) if isinstance(w, tuple) else w for i, w in enumerate(CODE)]
    struct.pack_into(f"<{len(words)}I", data, kernel.offset(cave, CAVE_SIZE), *words)
    struct.pack_into("<I", data, kernel.offset(SITE, 4), _b(SITE, cave, 0))
    struct.pack_into("<I", data, kernel.offset(FLAG, 4), NEW_FLAG)


class AmfiXmlEntitlements(Patch):
    id = "kc.amfi_xml_entitlements"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    after = ("kc.macos_kextport",)          # MESSAGE 是扩区之后的地址，扩区前读不到
    note = "AMFI：只有 XML 权限的旧签名请 amfid 转成 DER，旧版 Mac 程序能启动、权限生效"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        va, text = MESSAGE
        if kernel.read(va, len(text)) != text:
            raise ValueError("AMFI 的 DER 权限报错变化")
        apply_words(data, kernel, allocate_prelink(kernel, CAVE_SIZE))
        out = ctx.wk("kc.amfi-xml-entitlements.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
