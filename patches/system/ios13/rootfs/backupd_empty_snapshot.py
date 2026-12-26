"""Handle an empty legacy MBS backup record without inserting a null UDID."""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

SOURCE = "System/Library/PrivateFrameworks/MobileBackup.framework/backupd"
OFFSET = 0x127dc4
BEFORE = bytes.fromhex("200900b4")  # cbz x0, Null-backup-UDID assertion
AFTER = bytes.fromhex("a00500b4")   # cbz x0, existing void-return epilogue


def build_backupd(ctx):
    directory = Path(ctx.wk("backupd-empty-snapshot"))
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "backupd"
    source = Path(ctx.mount_userland()) / SOURCE
    output.write_bytes(macho_patch.edit(source.read_bytes(), [(OFFSET, BEFORE, AFTER)], "backupd"))
    macho_patch.sign(output, macho_patch.PRESERVE)
    return str(output)


class BackupdEmptySnapshot(SourceOverlay):
    id = "rootfs.backupd_empty_snapshot"
    feature = "core"
    note = "允许旧 MBS 接口返回无备份标识的空记录"
    items = (
        SourceItem(source="patch:backupd-empty-snapshot", dest=SOURCE,
                   op="patch", depends_on_signing=True,
                   mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        return build_backupd(ctx)
