"""installd 在没有任何 App 容器时仍能装第一个免费签名 App（实现见 system_fixes.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.rootfs.system_fixes import INSTALLD, build_installd


class InstalldEmptyContainers(SourceOverlay):
    id = "rootfs.installd_empty_containers"
    versions = ("ios14", "ios15")
    feature = "core"
    note = "允许首个免费签名 App 在 Application 容器为空时安装"
    items = (SourceItem(source="patch:installd-empty-containers", dest=INSTALLD, op="patch", depends_on_signing=True,
                        mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_installd(ctx)
