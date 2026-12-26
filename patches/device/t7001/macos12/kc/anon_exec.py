"""普通匿名内存可以先写后执行（macOS 规则）：mmap/vm_allocate 出来的 rw 页 mprotect 成 rx 之后不再被杀。

macOS 上没开强化运行时、或带 allow-unsigned-executable-memory 的程序，可以不用 MAP_JIT，直接把写好的匿名页改成可执行。
LuaJIT 就是这样（mpv、IINA 的脚本，LÖVE 等），不少自带 JIT 的程序也是。iPadOS 内核对所有进程强制代码签名，
mprotect 照样成功，但第一次执行时缺页处理发现这页没有签名，进程被杀：CODESIGNING，Invalid Page。
cs_enforcement_disable=1 管不到这里。

规则照 macOS：开了强化运行时（CS_RUNTIME）又没有 allow-unsigned-executable-memory（或范围更大的
disable-executable-page-protection）权限的程序，仍然不行。分两处：

1. check_for_signature，每次 exec/spawn 时：原来是 vm_map_cs_enforcement_set(map, csflags & CS_ENFORCEMENT)，写进 map 的
   cs_enforcement 位。这份内核没有代码按这一位做判断（对整个内核核对过：只有 vm_map_fork 把它抄给子进程的 map；
   pmap+0x97 那份副本只写不读）。改成存“是否严格”：CS_RUNTIME 且没有上面两个权限。这时 p->task、p_textvp 已经是新程序的，
   内核自己也刚在前面按同一个 task 查过 JIT 权限。共享区的子 map 建立时置 1（vm_shared_region_create），保持严格。
2. vm_map_lookup_and_lock_object 填 fault_info 时：
       fault_info->cs_bypass = entry->used_for_jit || entry->vme_resilient_codesign
   改成再加一项：entry->protection 带 VM_PROT_EXECUTE、对象是匿名内存（object->internal）、且 *real_map 不是严格的。
   看的是缺页所在的 map（real_map 参数），不是当前进程：别的任务替它缺页时也对。

直接映射文件的代码（程序、动态库、dyld 共享缓存）对象不是 internal，照旧验签。被写时复制过的代码页（断点、热补丁）
顶层对象是 internal，也按上面的规则，和 macOS 上没有强制签名的进程一样。
同时可写可执行（没有 MAP_JIT）仍然不行，由 vm_map_enter / vm_map_protect 去掉执行权限，macOS 在 arm64 上也不允许。
只有 XML 权限的旧签名，内核认不出它的权限：开了强化运行时的这类程序按没有权限处理（严格）。

字段位置（按 xnu-8020.140.41 osfmk/vm/vm_map.h、vm_object.h 的位域算，并与内核里其它读法对过）：
entry+0x48：protection 第 7–10 位（执行是第 9 位）、used_for_jit 第 23 位、vme_resilient_codesign 第 26 位；
object+0x74：internal 第 16 位；map+0x94：cs_enforcement 第 14 位；proc+0x10：task。
依据：vm_map.c（12679、13804–13809、19945）、vm_fault.c（2654、2714）、kern_exec.c（6862–6877）。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff007213964
#           ldr w9, [x22, #0x48]; and w11, w10, #~0xe; orr w10, w10, #8; mov w12, #0x4800000; tst x9, x12; csel w9, w11, w10, eq
WORDS = (0xB9404AC9, 0x121C714B, 0x321D014A, 0x52A0900C, 0xEA0C013F, 0x1A8A0169)
FIRST = SITE - 16
CODE = (0xEA0C013F,         # tst x9, x12（原指令：JIT 或 resilient → ne，放行）
        0x54000161,         # b.ne 1f
        0x36480149,         # tbz w9, #9, 1f（不可执行：仍是 eq）
        0xF94001AC,         # ldr x12, [x13]（*object，上面刚写进去，不为空；x12 之后先写后读）
        0xB940758C,         # ldr w12, [x12, #0x74]
        0x7210019F,         # tst w12, #0x10000（internal）
        0x540000C0,         # b.eq 1f
        0xF94013AC,         # ldr x12, [x29, #0x20]（real_map 参数，栈上传来的）
        0xF940018C,         # ldr x12, [x12]
        0xB940958C,         # ldr w12, [x12, #0x94]
        0x2A2C03EC,         # mvn w12, w12
        0x7212019F)         # tst w12, #0x4000（不严格 → ne，放行）
#       1: b SITE + 4

EXEC_SITE = 0xfffffff00757537c
EXEC_FIRST = EXEC_SITE - 8
#             ldr x8, [x19, #0x10]; ldr x22, [x8, #0x28]; ubfx w24, w0, #12, #1（CS_ENFORCEMENT）; mov x0, x22
EXEC_WORDS = (0xF9400A68, 0xF9401516, 0x530C3018, 0xAA1603E0)
HAS_ENTITLEMENT = 0xfffffff007763c60         # _IOTaskHasEntitlement(task, name)
HAS_ENTITLEMENT_WORD = 0xA9BD57F6            # 它的第一条：stp x22, x21, [sp, #-0x30]!
NAMES = b"com.apple.security.cs.allow-unsigned-executable-memory\0com.apple.security.cs.disable-executable-page-protection\0"
# 换掉算 w24 的那条。x19 = proc，w0 = csflags；x0、x1、x30 等反正会被后面紧接着的调用破坏，x22、x24 由被调函数保存
EXEC_CODE = (0x53104018,    # ubfx w24, w0, #16, #1（CS_RUNTIME）
             0x34000158,    # cbz w24, 3f
             0xF9400A60,    # ldr x0, [x19, #0x10]（p->task）
             0x10000121,    # adr x1, NAMES
             None,          # bl _IOTaskHasEntitlement
             0x37000080,    # tbnz w0, #0, 2f
             0xF9400A60,    # ldr x0, [x19, #0x10]
             0x70000241,    # adr x1, NAMES + 55（第二个名字）
             None,          # bl _IOTaskHasEntitlement
             0x52000018,    # 2: eor w24, w0, #1
             0x12000318)    # and w24, w24, #1
#            3: b EXEC_SITE + 4；后面是 NAMES
EXEC_SIZE = (4 * (len(EXEC_CODE) + 1) + len(NAMES) + 3) & ~3
CAVE_SIZE = 4 * (len(CODE) + 1)


def _b(pc, target, link=0):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"跳转超出范围：{pc:#x} → {target:#x}")
    return 0x14000000 | link << 31 | ((delta >> 2) & 0x3FFFFFF)


def exec_block(cave):
    """check_for_signature 用的那段（指令 + 两个权限名），放在 cave。"""
    words = [_b(cave + 4 * i, HAS_ENTITLEMENT, 1) if w is None else w for i, w in enumerate(EXEC_CODE)]
    words.append(_b(cave + 4 * len(words), EXEC_SITE + 4))
    return (struct.pack(f"<{len(words)}I", *words) + NAMES).ljust(EXEC_SIZE, b"\0")


def apply_words(data, kernel, cave, exec_cave):
    """原地改 bytearray；两个 cave 是 CAVE_SIZE、EXEC_SIZE 字节的空闲可执行内存。原指令不符、代码洞不空就拒绝。"""
    for va, old in ((FIRST, WORDS), (EXEC_FIRST, EXEC_WORDS), (HAS_ENTITLEMENT, (HAS_ENTITLEMENT_WORD,)),
                    (cave, (0,) * (CAVE_SIZE // 4)), (exec_cave, (0,) * (EXEC_SIZE // 4))):
        if struct.unpack_from(f"<{len(old)}I", data, kernel.offset(va, 4 * len(old))) != old:
            raise ValueError(f"{va:#x} 原内容不符（内核变了？）")
    struct.pack_into(f"<{len(CODE) + 1}I", data, kernel.offset(cave, CAVE_SIZE), *CODE,
                     _b(cave + 4 * len(CODE), SITE + 4))
    struct.pack_into("<I", data, kernel.offset(SITE, 4), _b(SITE, cave))
    at = kernel.offset(exec_cave, EXEC_SIZE)
    data[at:at + EXEC_SIZE] = exec_block(exec_cave)
    struct.pack_into("<I", data, kernel.offset(EXEC_SITE, 4), _b(EXEC_SITE, exec_cave))


class AnonExec(Patch):
    id = "kc.anon_exec"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "匿名内存 rw → rx 后可以执行，不必 MAP_JIT（LuaJIT：mpv、IINA 等）；强化运行时的程序照 macOS 要有权限"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        cave = allocate_prelink(kernel, CAVE_SIZE + EXEC_SIZE)
        apply_words(data, kernel, cave, cave + CAVE_SIZE)
        out = ctx.wk("kc.anon-exec.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
