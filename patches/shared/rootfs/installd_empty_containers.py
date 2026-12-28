"""installd 的 -[MIFreeProfileValidatedAppTracker _onQueue_discoverReferencesWithError:]：容器查询返回空且错误是 1
（没有任何容器）时当成功返回，第一个免费签名 App 才装得上。"""
from pathlib import Path
import struct

from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

SOURCE = "usr/libexec/installd"
# 文件偏移：出错分支、函数收尾、取日志对象的字面量
SITES = {"ios13": (0x537c0, 0x5384c, 0xc8ee0), "ios14": (0x43fa0, 0x4402c, 0xd0ff8), "ios15": (0x4b2c0, 0x4b344, 0xd9a18)}

NOP, LDR_ERROR, STR_ERROR = 0xd503201f, 0xf9400fe8, 0xf90003e8      # ldr x8,[sp,#0x18]; str x8,[sp]
CMP_ONE, B_NE, MOV_TRUE = 0xf100051f, 0x54000061, 0x52800020         # cmp x8,#1; b.ne +3; mov w0,#1


def _ldr_x2(at, literal):
    return 0x58000002 | ((literal - at) >> 2 & 0x7ffff) << 5


def block(original, at, epilogue, literal):
    """original = 出错分支开头的 9 条指令；两个 adr 留在原位，取日志对象的 ldr 换位置后重算。"""
    words = struct.unpack("<9I", original)
    if words[:5] != (NOP, NOP, _ldr_x2(at + 8, literal), LDR_ERROR, STR_ERROR) or words[6] != NOP or words[8] != NOP:
        raise ValueError("installd 出错分支与预期不符")
    return struct.pack("<9I", LDR_ERROR, CMP_ONE, B_NE, MOV_TRUE, isa.b(at + 16, epilogue),
                       words[5], _ldr_x2(at + 24, literal), words[7], STR_ERROR)


class InstalldEmptyContainers(SourceOverlay):
    id = "rootfs.installd_empty_containers"
    versions = tuple(SITES)
    note = "允许首个免费签名 App 在 Application 容器为空时安装"
    items = (SourceItem(source="patch:installd", dest=SOURCE, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        at, epilogue, literal = SITES[ctx.t["version"]]
        data = (Path(ctx.mount_userland()) / SOURCE).read_bytes()
        original = data[at:at + 36]
        output = Path(ctx.wk(name))
        output.write_bytes(macho_patch.edit(data, [(at, original, block(original, at, epilogue, literal))], name))
        macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
        return str(output)
