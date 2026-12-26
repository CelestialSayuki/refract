"""installd 在没有任何 App 容器时仍能装第一个免费签名 App（实现见 ios14/impl/rootfs/system_fixes.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios14.impl.rootfs.system_fixes import INSTALLD, FIX15, build_installd


class InstalldEmptyContainers(SourceOverlay):
    id = "rootfs.installd_empty_containers"
    feature = "core"
    note = "允许首个免费签名 App 在 Application 容器为空时安装"
    items = (SourceItem(source="patch:installd-empty-containers", dest=INSTALLD, op="patch", depends_on_signing=True,
                        mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_installd(ctx, FIX15)
