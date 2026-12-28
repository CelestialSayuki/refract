"""13 上修过的两处在 14.8、15.8.8 里代码相同（问题见 t7000/ios13 的同名补丁），这里只换地址。

backupd   -[MBServiceCache addBackup:lastModified:]：记录没有 backupUDID 时走断言。改为跳到函数收尾，
          x0 此时是 0，末尾那条 objc_msgSend 发给 nil，直接返回。
installd  -[MIFreeProfileValidatedAppTracker _onQueue_discoverReferencesWithError:]：容器查询返回空且错误是 1
          （没有任何容器）时当成功返回。
偏移都是文件偏移；(backupd 的 cbz, installd 的出错分支, installd 的收尾, 取日志对象的字面量地址)。
"""
import struct
from pathlib import Path

from patches.system.ios13.rootfs.backupd_empty_snapshot import AFTER, SOURCE as BACKUPD
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

INSTALLD = "usr/libexec/installd"
BEFORE = bytes.fromhex("400800b4")      # cbz x0 → 断言；AFTER 同 13（cbz x0, +0xb4），两版这段距离都正好是收尾
FIXES = {
    "ios14": (0x133a20, 0x43fa0, 0x4402c, 0xd0ff8),
    "ios15": (0xed48, 0x4b2c0, 0x4b344, 0xd9a18),
}

NOP, LDR_ERROR, STR_ERROR = 0xd503201f, 0xf9400fe8, 0xf90003e8      # ldr x8,[sp,#0x18]; str x8,[sp]
CMP_ONE, B_NE, MOV_TRUE = 0xf100051f, 0x54000061, 0x52800020         # cmp x8,#1; b.ne +3; mov w0,#1


def _ldr_x2(at, literal):
    return 0x58000002 | ((literal - at) >> 2 & 0x7ffff) << 5


def installd_block(original, block, epilogue, literal):
    """original = 出错分支开头的 9 条指令；两个 adr 留在原位，取日志对象的 ldr 换位置后重算。"""
    words = struct.unpack("<9I", original)
    if words[:5] != (NOP, NOP, _ldr_x2(block + 8, literal), LDR_ERROR, STR_ERROR) or words[6] != NOP or words[8] != NOP:
        raise ValueError("installd 出错分支与预期不符")
    return struct.pack("<9I", LDR_ERROR, CMP_ONE, B_NE, MOV_TRUE, isa.b(block + 16, epilogue),
                       words[5], _ldr_x2(block + 24, literal), words[7], STR_ERROR)


def _write(ctx, name, source, sites):
    output = Path(ctx.wk("system-fixes")) / name
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(macho_patch.edit(source, sites, name))
    return output


def build_backupd(ctx):
    release = FIXES[ctx.t["version"]]
    source = (Path(ctx.mount_rootfs("j96")) / BACKUPD).read_bytes()
    output = _write(ctx, "backupd", source, [(release[0], BEFORE, AFTER)])
    macho_patch.sign(output, macho_patch.PRESERVE)
    return str(output)


def build_installd(ctx):
    _, block, epilogue, literal = FIXES[ctx.t["version"]]
    source = (Path(ctx.mount_rootfs("j96")) / INSTALLD).read_bytes()
    original = source[block:block + 36]
    output = _write(ctx, "installd", source, [(block, original, installd_block(original, block, epilogue, literal))])
    macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
    return str(output)
