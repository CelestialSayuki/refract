"""backupd 接受没有备份标识的记录（实现见 ios14/impl/rootfs/system_fixes.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios14.impl.rootfs.system_fixes import BACKUPD, FIX15, build_backupd


class BackupdEmptySnapshot(SourceOverlay):
    id = "rootfs.backupd_empty_snapshot"
    feature = "core"
    note = "允许旧 MBS 接口返回无备份标识的空记录"
    items = (SourceItem(source="patch:backupd-empty-snapshot", dest=BACKUPD, op="patch", depends_on_signing=True,
                        mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_backupd(ctx, FIX15)
