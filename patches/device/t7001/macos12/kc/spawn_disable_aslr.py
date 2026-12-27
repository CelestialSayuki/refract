"""posix_spawn 支持 _POSIX_SPAWN_DISABLE_ASLR（0x100，macOS 规则）：按程序关掉地址随机化。

iOS 版 xnu 按 SECURE_KERNEL 编译，exec_copyin 之后处理 px_sa.psa_flags 时没有这一项，标志被悄悄忽略；
后面 load_machfile 里按 IMGPF_DISABLE_ASLR 跳过随机偏移的代码还在。于是要求固定地址的程序在 iPad 上起不来：
主程序总被随机偏移，而且它下面的地址不许映射（vm_map 的下限就是主程序起点）。lldb 等调试器也用这个标志。

posix_spawn 里只有带属性时才走的一段（跳过它的分支直接到 END）：
    if (psa_flags & HIGH_BITS_ASLR) ip_flags |= 0x200;
    if ((psa_apptype & 0xf00) == DRIVER) ip_flags |= 0x800;
原来 12 条指令、三次读写 ip_flags；改成一次读写，正好放得下第三项：
    if (psa_flags & DISABLE_ASLR) ip_flags |= 0x20;
原来两项行为不变，不用代码洞。setuid/setgid 程序仍由 exec_check_permissions 清掉这个标志，照样随机化。
w9、w10 在 END 之后到下一次 bl 之间没有人读。
依据：xnu-8020.140.41 bsd/kern/kern_exec.c（3669、3675、3693、3706、5865）、mach_loader.c（537）、bsd/sys/spawn.h、imgact.h。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff00757339c
OLD = (0x79C183E8, 0x36F80088, 0xB9404AA8, 0x32170108, 0xB9004AA8, 0xB940E7E8,
       0x12180D08, 0x711C011F, 0x54000081, 0xB9404AA8, 0x32150108, 0xB9004AA8)
NEW = (0xB9404AA9,          # ldr  w9, [x21, #0x48]        imgp->ip_flags
       0x794183E8,          # ldrh w8, [sp, #0xc0]         psa_flags
       0x530F3D0A,          # ubfx w10, w8, #15, #1        HIGH_BITS_ASLR
       0x2A0A2529,          # orr  w9, w9, w10, lsl #9     IMGPF_HIGH_BITS_ASLR
       0x5308210A,          # ubfx w10, w8, #8, #1         DISABLE_ASLR
       0x2A0A1529,          # orr  w9, w9, w10, lsl #5     IMGPF_DISABLE_ASLR
       0xB940E7E8,          # ldr  w8, [sp, #0xe4]         psa_apptype
       0x12180D08,          # and  w8, w8, #0xf00
       0x711C011F,          # cmp  w8, #0x700              PROC_TYPE_DRIVER
       0x3215012A,          # orr  w10, w9, #0x800         IMGPF_DRIVER
       0x1A890149,          # csel w9, w10, w9, eq
       0xB9004AA9)          # str  w9, [x21, #0x48]


def apply_words(data, kernel):
    """原地改 bytearray；原指令不符就拒绝。"""
    offset = kernel.offset(SITE, 4 * len(OLD))
    if struct.unpack_from(f"<{len(OLD)}I", data, offset) != OLD:
        raise ValueError(f"{SITE:#x} 原内容不符（内核变了？）")
    struct.pack_into(f"<{len(NEW)}I", data, offset, *NEW)


class SpawnDisableAslr(Patch):
    id = "kc.spawn_disable_aslr"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "posix_spawn 的 _POSIX_SPAWN_DISABLE_ASLR 生效（要求固定地址的程序、调试器）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        apply_words(data, kernel)
        out = ctx.wk("kc.spawn-disable-aslr.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
