"""只有 XML 权限、没有 DER 权限的程序不再一启动就被杀。

2021 年之前的 Xcode 签名只写 XML 权限（特殊槽 5），没有 DER（槽 7）。macOS 12 的内核会让 amfid 补一份，照常启动；
iPadOS 15 的 AMFI 直接拒绝（"binary has XML entitlements but no DER slot is present."），execve 之后被杀，
崩溃报告是 namespace EXEC、"Bad Mach-O"。很多还在用的旧版 Mac 程序因此打不开，例如 Geekbench 5.5.1。

读权限的函数（0xfffffff005ba9628）里，DER 为空时跳到报错；改成跳到"没有任何权限"那条正常路径，由它建一份空的权限对象。
代价：这类程序的权限内核不认，只能当没有。用户态经 csops 读到的 XML 不变。
内核里有现成的转换（0xfffffff005ba5114，请 amfid 把 XML 转成 DER），但 iPadOS 上没有代码调用它，这里没有去接。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff005ba97cc
OLD, NEW = 0xB4000208, 0xB4FFFB68            # cbz x8, <报错> → cbz x8, 0xfffffff005ba9738（没有权限的路径）
MESSAGE = (0xfffffff0051eb4fa, b"entitlement validation failed, binary has XML entitlements but no DER slot is present.")


class AmfiXmlEntitlements(Patch):
    id = "kc.amfi_xml_entitlements"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    after = ("kc.macos_kextport",)          # MESSAGE 是扩区之后的地址，扩区前读不到
    note = "AMFI：只有 XML 权限的旧签名（没有 DER）按没有权限放行，旧版 Mac 程序才能启动"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        va, text = MESSAGE
        if kernel.read(va, len(text)) != text:
            raise ValueError("AMFI 的 DER 权限报错变化")
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("AMFI 的 DER 权限检查变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.amfi-xml-entitlements.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
