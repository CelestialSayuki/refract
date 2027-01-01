"""17.7.12 有四个程序是按 16K 页签名的（它只支持 A10 以上），A7/A8 内核只认 4K 页，一启动就被杀：installd 起不来，
lsd 等它、SpringBoard 等 lsd，停在空白屏。全系统只有这四个，按 4K 页重签，内容不动。"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

HELPER = "com.apple.MobileInstallationHelperService"
FILES = {
    "installd": "usr/libexec/installd",
    HELPER: f"System/Library/PrivateFrameworks/MobileInstallation.framework/XPCServices/{HELPER}.xpc/{HELPER}",
    "AppUserDataMigrator": "System/Library/DataClassMigrators/AppUserDataMigrator.migrator/AppUserDataMigrator",
    "SystemAppMigrator": "System/Library/DataClassMigrators/SystemAppMigrator.migrator/SystemAppMigrator",
}


class PageSize(SourceOverlay):
    id = "rootfs.page_size"
    note = "16K 页签名的程序按 4K 页重签"
    items = tuple(SourceItem(source=f"patch:{name}", dest=dest, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0)
                  for name, dest in FILES.items())

    def patch(self, ctx, name, item):
        output = Path(ctx.wk(f"page_size/{name}"))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes((Path(ctx.mount_userland()) / item.dest).read_bytes())
        macho_patch.sign(output, macho_patch.PRESERVE, verify=True)
        return str(output)
