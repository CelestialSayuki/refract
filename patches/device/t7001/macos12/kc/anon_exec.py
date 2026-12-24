"""普通匿名内存可以先写后执行（macOS 规则）：mmap/vm_allocate 出来的 rw 页 mprotect 成 rx 之后不再被杀。

macOS 上没开强化运行时、或带 allow-unsigned-executable-memory 的程序，可以不用 MAP_JIT，直接把写好的匿名页改成可执行。
LuaJIT 就是这样（mpv、IINA 的脚本，LÖVE 等），不少自带 JIT 的程序也是。iPadOS 内核对所有进程强制代码签名，
mprotect 照样成功，但第一次执行时缺页处理发现这页没有签名，进程被杀：CODESIGNING，Invalid Page。
cs_enforcement_disable=1 管不到这里。

vm_map_lookup_and_lock_object 填 fault_info 时：
    fault_info->cs_bypass = entry->used_for_jit || entry->vme_resilient_codesign
改成再加一项：entry->protection 带 VM_PROT_EXECUTE，且它的对象是匿名内存（object->internal）。
直接映射文件的代码（程序、动态库、dyld 共享缓存）对象不是 internal，照旧验签。被写时复制过的代码页（断点、热补丁）
顶层对象是 internal，也放行，和 macOS 上没有强制签名的进程一样。
同时可写可执行（没有 MAP_JIT）仍然不行，由 vm_map_enter / vm_map_protect 去掉执行权限，macOS 在 arm64 上也不允许。

字段位置（按 xnu-8020.140.41 osfmk/vm/vm_map.h、vm_object.h 的位域算，并与内核里其它读法对过）：
entry+0x48：protection 第 7–10 位（执行是第 9 位）、used_for_jit 第 23 位、vme_resilient_codesign 第 26 位；
object+0x74：internal 第 16 位。
依据：vm_map.c（13804–13809）、vm_fault.c（2654、2714）。
"""
import struct

from core.patch import Patch
from patches.lib.cave import allocate_prelink
from patches.lib.kernel import Kernel

SITE = 0xfffffff007213964
#           ldr w9, [x22, #0x48]; and w11, w10, #~0xe; orr w10, w10, #8; mov w12, #0x4800000; tst x9, x12; csel w9, w11, w10, eq
WORDS = (0xB9404AC9, 0x121C714B, 0x321D014A, 0x52A0900C, 0xEA0C013F, 0x1A8A0169)
FIRST = SITE - 16
CODE = (0xEA0C013F,         # tst x9, x12（原指令：JIT 或 resilient → ne，放行）
        0x540000A1,         # b.ne 1f
        0x36480089,         # tbz w9, #9, 1f（不可执行：仍是 eq）
        0xF94001AC,         # ldr x12, [x13]（*object，上面刚写进去，不为空；x12 之后先写后读）
        0xB940758C,         # ldr w12, [x12, #0x74]
        0x7210019F)         # tst w12, #0x10000（internal）
#       1: b SITE + 4
CAVE_SIZE = 4 * (len(CODE) + 1)


def _b(pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"跳转超出范围：{pc:#x} → {target:#x}")
    return 0x14000000 | ((delta >> 2) & 0x3FFFFFF)


def apply_words(data, kernel, cave):
    """原地改 bytearray；cave 是 CAVE_SIZE 字节的空闲可执行内存。原指令不符、代码洞不空就拒绝。"""
    for va, old in ((FIRST, WORDS), (cave, (0,) * (CAVE_SIZE // 4))):
        if struct.unpack_from(f"<{len(old)}I", data, kernel.offset(va, 4 * len(old))) != old:
            raise ValueError(f"{va:#x} 原内容不符（内核变了？）")
    struct.pack_into(f"<{len(CODE) + 1}I", data, kernel.offset(cave, CAVE_SIZE), *CODE,
                     _b(cave + 4 * len(CODE), SITE + 4))
    struct.pack_into("<I", data, kernel.offset(SITE, 4), _b(SITE, cave))


class AnonExec(Patch):
    id = "kc.anon_exec"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "匿名内存 rw → rx 后可以执行，不必 MAP_JIT（LuaJIT：mpv、IINA 等）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        apply_words(data, kernel, allocate_prelink(kernel, CAVE_SIZE))
        out = ctx.wk("kc.anon-exec.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
