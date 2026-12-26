"""MAP_JIT 区域允许共享给别的进程（macOS 规则）。

macOS 的 OpenGL 着色器编译服务 CVMServer 把编好的代码放在 MAP_JIT 内存里，用 mach_make_memory_entry_64 做成内存条目交给
程序映射。iOS 版 xnu（8020）里 VM_MAP_IS_ALIEN() 恒为真，这条路在三处走不通，全部按 macOS 的结果改：

1. ALLOW_JIT_SHARING 为假（vm_map_remap_extract，SHARE）：做条目一律返回 KERN_INVALID_ARGUMENT。CVMServer 的失败路径又把
   着色器留在“正在编译”，下一个要它的程序一来就空指针崩溃（_cvmsSetConnectionThread+48），在等它的 Grapher 跟着卡死。
     tbz w9, #0x17（src_entry->used_for_jit）; ldr x10, [sp, #0xa0]; tbz w10, #0x10（vmkf_copy_same_map）→ 失败
2. ALLOW_JIT_COPY 为假（vm_map_entry_copy，同一处）：新条目（x25）的 used_for_jit 被清掉。上面后两条指令只有源是 JIT 时
   才走到，改成跳到代码洞，把标记补回去。
3. vm_map_enter_mem_object 按条目逐段映射时（ENTER），macOS 有 `if (copy_entry->used_for_jit) vmkf_map_jit = TRUE`，
   iOS 编译时去掉了，vmk_flags（x5）里没有它。在各条路汇合之后、调 vm_map_enter 之前跳到代码洞，
   按条目（x28）的 used_for_jit 给出 vmkf_map_jit。

只改 1 不够：对方拿到的映射没有 used_for_jit，一访问就被代码签名检查杀掉（上机：CODESIGNING，Invalid Page；
“桌面与屏幕保护程序”面板因此崩溃）。启动参数 cs_enforcement_disable=1 管不到这里。
依赖 kc.multiple_jit：vm_map_entry_insert 只给进程里第一个 JIT 区域标 used_for_jit，没有它，已有 JIT 区域的程序和第二个
着色器的映射仍拿不到标记。
与 macOS 仍不同的一点：带 vmkf_map_jit 的映射按 iOS 规则（ALLOW_JIT_INHERIT 为假）不被 fork 继承，和 iOS 上自己 mmap 的
JIT 区域一样；只 fork 不 exec 的子进程看不到这段着色器内存。
KEEP_JIT 那一处也管 vm_remap：重映射 JIT 区域得到的映射同样保留标记，跨进程也允许，与 macOS 一致。
依据：xnu-8020.140.41 osfmk/vm/vm_map.c（441–456、4475–4479、16833–16855）、vm_map.h（1656–1674）、vm_fault.c（2714）。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel

NOP = 0xD503201F
SHARE = 0xfffffff007218308
SHARE_WORDS = (0x36B80069, 0xF94053EA, 0x368029CA)   # tbz w9, #0x17; ldr x10, [sp, #0xa0]; tbz w10, #0x10, …218848
ENTER = 0xfffffff00720c958
ENTER_WORDS = (0xAA1403E0, 0xAA1A03E2, 0xD2800003)   # mov x0, x20; mov x2, x26; mov x3, #0
KEEP_JIT = (0xB9404B2A,     # ldr w10, [x25, #0x48]
            0x3209014A,     # orr w10, w10, #0x800000（used_for_jit）
            0xB9004B2A)     # str w10, [x25, #0x48]；w10 之后先写后读
PASS_JIT = (0xB9404B89,     # ldr w9, [x28, #0x48]；w9 之后不再用
            0x53175D29,     # ubfx w9, w9, #23, #1
            0x2A0910A5,     # orr w5, w5, w9, lsl #4（vmkf_map_jit；x5 可能已有 vmkf_submap）
            ENTER_WORDS[0])
CAVE_SIZE = 4 * (len(KEEP_JIT) + 1 + len(PASS_JIT) + 1)


def _b(pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"跳转超出范围：{pc:#x} → {target:#x}")
    return 0x14000000 | ((delta >> 2) & 0x3FFFFFF)


def apply_words(data, kernel, cave):
    """原地改 bytearray；cave 是 CAVE_SIZE 字节的空闲可执行内存。原指令不符、代码洞不空就拒绝。"""
    for va, old in ((SHARE, SHARE_WORDS), (ENTER, ENTER_WORDS), (cave, (0,) * (CAVE_SIZE // 4))):
        if struct.unpack_from(f"<{len(old)}I", data, kernel.offset(va, 4 * len(old))) != old:
            raise ValueError(f"{va:#x} 原内容不符（内核变了？）")
    keep, enter = cave, cave + 4 * (len(KEEP_JIT) + 1)
    end = cave + CAVE_SIZE
    code = (*KEEP_JIT, _b(enter - 4, SHARE + 12), *PASS_JIT, _b(end - 4, ENTER + 4))
    struct.pack_into(f"<{len(code)}I", data, kernel.offset(cave, CAVE_SIZE), *code)
    struct.pack_into("<2I", data, kernel.offset(SHARE + 4, 8), _b(SHARE + 4, keep), NOP)
    struct.pack_into("<I", data, kernel.offset(ENTER, 4), _b(ENTER, enter))


class JitSharing(Patch):
    id = "kc.jit_sharing"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean", "kc.multiple_jit")
    note = "MAP_JIT 区域可以共享给别的进程并在那边执行（OpenGL 着色器编译服务 CVMServer 才能用）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        apply_words(data, kernel, allocate_prelink(kernel, CAVE_SIZE))
        out = ctx.wk("kc.jit-sharing.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
