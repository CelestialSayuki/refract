from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch


SOURCE = "usr/libexec/installd"
OFFSET = 0x537C0
BEFORE = bytes.fromhex(
    "1f2003d5"  # nop
    "1f2003d5"  # nop
    "c2b83a58"  # ldr x2, log object
    "e80f40f9"  # ldr x8, [sp, #0x18]
    "e80300f9"  # str x8, [sp]
    "e0b33670"  # adr x0, function name
    "1f2003d5"  # nop
    "a6324010"  # adr x6, error message
    "1f2003d5"  # nop
)
AFTER = bytes.fromhex(
    "e80f40f9"  # ldr x8, [sp, #0x18]
    "1f0500f1"  # cmp x8, #1
    "61000054"  # b.ne real-error
    "20008052"  # mov w0, #1
    "1f000014"  # b return-epilogue
    "e0b33670"  # real-error: adr x0, function name
    "42b83a58"  # ldr x2, log object (relocated literal load)
    "a6324010"  # adr x6, error message
    "e80300f9"  # str x8, [sp]
)


def build_installd(ctx):
    source = Path(ctx.mount_userland()) / SOURCE
    directory = Path(ctx.wk("installd-empty-containers"))
    output = directory / "installd"
    directory.mkdir(parents=True, exist_ok=True)
    output.write_bytes(macho_patch.edit(source.read_bytes(), [(OFFSET, BEFORE, AFTER)], "installd"))
    macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
    return str(output)


class InstalldEmptyContainers(SourceOverlay):
    id = "rootfs.installd_empty_containers"
    feature = "core"
    note = "允许首个免费签名 App 在 Application 容器为空时安装"
    items = (
        SourceItem(source="patch:installd-empty-containers",
                   dest="usr/libexec/installd", op="patch",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        return build_installd(ctx)
