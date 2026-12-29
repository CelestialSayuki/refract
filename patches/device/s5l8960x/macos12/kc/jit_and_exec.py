"""XNU 多 JIT / JIT 共享 / 匿名内存可执行补丁（J96 19H422 与 J81 19H422 XNU 逐字节一致）。"""
import struct

from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep

NOP = 0xD503201F

# multiple_jit
MJ_SITES = (
    (0xfffffff007215360, 0x37100528),
    (0xfffffff00720fcfc, 0x375000CA),
)

# jit_sharing
JS_SHARE = 0xfffffff007218308
JS_SHARE_WORDS = (0x36B80069, 0xF94053EA, 0x368029CA)
JS_ENTER = 0xfffffff00720c958
JS_ENTER_WORDS = (0xAA1403E0, 0xAA1A03E2, 0xD2800003)
JS_KEEP_JIT = (0xB9404B2A, 0x3209014A, 0xB9004B2A)
JS_PASS_JIT = (0xB9404B89, 0x53175D29, 0x2A0910A5, JS_ENTER_WORDS[0])
JS_CAVE_SIZE = 4 * (len(JS_KEEP_JIT) + 1 + len(JS_PASS_JIT) + 1)

# anon_exec
AE_SITE = 0xfffffff007213964
AE_WORDS = (0xB9404AC9, 0x121C714B, 0x321D014A, 0x52A0900C, 0xEA0C013F, 0x1A8A0169)
AE_FIRST = AE_SITE - 16
AE_CODE = (0xEA0C013F, 0x54000161, 0x36480149, 0xF94001AC, 0xB940758C, 0x7210019F,
           0x540000C0, 0xF94013AC, 0xF940018C, 0xB940958C, 0x2A2C03EC, 0x7212019F)
AE_EXEC_SITE = 0xfffffff00757537c
AE_EXEC_FIRST = AE_EXEC_SITE - 8
AE_EXEC_WORDS = (0xF9400A68, 0xF9401516, 0x530C3018, 0xAA1603E0)
AE_HAS_ENT = 0xfffffff007763c60
AE_HAS_ENT_WORD = 0xA9BD57F6
AE_NAMES = b"com.apple.security.cs.allow-unsigned-executable-memory\0com.apple.security.cs.disable-executable-page-protection\0"
AE_EXEC_CODE = (0x53104018, 0x34000158, 0xF9400A60, 0x10000121, None, 0x37000080,
                0xF9400A60, 0x70000241, None, 0x52000018, 0x12000318)
AE_EXEC_SIZE = (4 * (len(AE_EXEC_CODE) + 1) + len(AE_NAMES) + 3) & ~3
AE_CAVE_SIZE = 4 * (len(AE_CODE) + 1)


def _b(pc, target, link=0):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"跳转超出范围：{pc:#x} → {target:#x}")
    return 0x14000000 | link << 31 | ((delta >> 2) & 0x3FFFFFF)


class MultipleJit(KernelStep):
    id = "kc.multiple_jit"
    feature = "macos"
    note = "MAP_JIT 允许多个区域"

    def edit(self, ctx, ed):
        for va, old in MJ_SITES:
            ed.write(va, old, NOP)


class JitSharing(KernelStep):
    id = "kc.jit_sharing"
    feature = "macos"
    requires = ("kc.base", "kc.multiple_jit")
    note = "MAP_JIT 区域可以共享给别的进程（CVMServer）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        cave = allocate_prelink(kernel, JS_CAVE_SIZE)
        for va, old in ((JS_SHARE, JS_SHARE_WORDS), (JS_ENTER, JS_ENTER_WORDS), (cave, (0,) * (JS_CAVE_SIZE // 4))):
            if struct.unpack_from(f"<{len(old)}I", data, kernel.offset(va, 4 * len(old))) != old:
                raise ValueError(f"{va:#x} 原内容不符")
        keep, enter = cave, cave + 4 * (len(JS_KEEP_JIT) + 1)
        end = cave + JS_CAVE_SIZE
        code = (*JS_KEEP_JIT, _b(enter - 4, JS_SHARE + 12), *JS_PASS_JIT, _b(end - 4, JS_ENTER + 4))
        struct.pack_into(f"<{len(code)}I", data, kernel.offset(cave, JS_CAVE_SIZE), *code)
        struct.pack_into("<2I", data, kernel.offset(JS_SHARE + 4, 8), _b(JS_SHARE + 4, keep), NOP)
        struct.pack_into("<I", data, kernel.offset(JS_ENTER, 4), _b(JS_ENTER, enter))


class AnonExec(KernelStep):
    id = "kc.anon_exec"
    feature = "macos"
    note = "匿名内存 rw → rx 后可以执行"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        cave = allocate_prelink(kernel, AE_CAVE_SIZE + AE_EXEC_SIZE)
        exec_cave = cave + AE_CAVE_SIZE
        for va, old in ((AE_FIRST, AE_WORDS), (AE_EXEC_FIRST, AE_EXEC_WORDS), (AE_HAS_ENT, (AE_HAS_ENT_WORD,)),
                        (cave, (0,) * (AE_CAVE_SIZE // 4)), (exec_cave, (0,) * (AE_EXEC_SIZE // 4))):
            if struct.unpack_from(f"<{len(old)}I", data, kernel.offset(va, 4 * len(old))) != old:
                raise ValueError(f"{va:#x} 原内容不符")
        struct.pack_into(f"<{len(AE_CODE) + 1}I", data, kernel.offset(cave, AE_CAVE_SIZE), *AE_CODE,
                         _b(cave + 4 * len(AE_CODE), AE_SITE + 4))
        struct.pack_into("<I", data, kernel.offset(AE_SITE, 4), _b(AE_SITE, cave))
        words = [_b(exec_cave + 4 * i, AE_HAS_ENT, 1) if w is None else w for i, w in enumerate(AE_EXEC_CODE)]
        words.append(_b(exec_cave + 4 * len(words), AE_EXEC_SITE + 4))
        block = (struct.pack(f"<{len(words)}I", *words) + AE_NAMES).ljust(AE_EXEC_SIZE, b"\0")
        at = kernel.offset(exec_cave, AE_EXEC_SIZE)
        data[at:at + AE_EXEC_SIZE] = block
        struct.pack_into("<I", data, kernel.offset(AE_EXEC_SITE, 4), _b(AE_EXEC_SITE, exec_cave))
