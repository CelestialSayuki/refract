"""锁屏按密码类型（4 位、6 位、数字、字母数字）选键盘；17 在 A7/A8 上读不到类型，一律弹完整键盘。

- usermanagerd：17 改从用户会话里读类型，旧系统留在钥匙包里的那份，只在用户数据单独成卷的
  机型（设备树 /filesystems 有 e-apfs）上搬过去。官方支持的 iPad 6 有这个标记，A7～A8X 没有。这里会话里没有就读钥匙包的。
- ManagedConfiguration：17 按 SEP 给的“密码代次”存取类型，A7/A8 的 SEP 不给，读出来也会丢掉。固定当作 0。
- profiled：改密码时新类型记在代次 + 1 下面。代次不会变，就记在原来那个下面，否则改完还是旧类型。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

CBZ = lambda at, to: 0x34000000 | ((to - at) // 4 & 0x7ffff) << 5     # cbz w0
LOG, READ, DONE, RELEASE = 0x302bc, 0x30360, 0x303ac, 0x30390         # 找不到会话时的日志（不打了，腾出位置）；会话里有没有这一项；返回；收尾
SPACE, COPY_BLOB = LOG + 4, 0xa66d4                                   # 桩：MKBKeyBagCopySystemOpaqueBlob
BINARIES = {                                                          # 文件偏移 = 虚拟地址 - 0x100000000
    "usermanagerd": (
        (LOG, CBZ(LOG, RELEASE), isa.b(LOG, RELEASE)),
        (READ, CBZ(READ, 0x303a8), CBZ(READ, SPACE)),
        (SPACE, 0xf90013ff, 0xf90013ff),                              # str xzr, [sp, #0x20]
        (SPACE + 4, 0x52800020, 0x910083e0),                          # add x0, sp, #0x20
        (SPACE + 8, isa.bl(SPACE + 8, 0x4724), isa.bl(SPACE + 8, COPY_BLOB)),
        (SPACE + 12, 0xaa0003f5, 0xf94013f3),                         # ldr x19, [sp, #0x20]
        (SPACE + 16, 0xaa1303e0, isa.b(SPACE + 16, DONE))),
    "profiled": ((0x81f78, 0x91000402, 0x91000002),),                 # add x2, x0, #1 → #0
}
GENERATION, ZERO = 0x1a32ceb90, 0x1e7fc76b8                           # MCKeybagCurrentPasscodeGeneration；这个库自己的 @0


def _words(*words):
    return b"".join(w.to_bytes(4, "little") for w in words)


class PasscodeType(SourceOverlay):
    id = "rootfs.passcode_type"
    feature = "core"
    note = "锁屏按密码类型弹数字键盘"
    items = tuple(SourceItem(source=f"patch:{name}", dest=f"usr/libexec/{name}", op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0)
                  for name in BINARIES)

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("passcode_type")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / item.dest).read_bytes(), BINARIES[name], name))
        macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
        return str(output)

    def cache_edits(self, ctx, cache):
        return ((GENERATION, _words(0xa9be4ff4, 0xa9017bfd, 0x910043fd),
                 _words(isa.adrp(GENERATION, ZERO, 0), isa.add_lo12(ZERO, 0), 0xd65f03c0)),)
