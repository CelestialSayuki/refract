"""M7 协处理器：15.8.8 的 oscard 和本机 12.5.8 的固件，做法见 system/ios16/rootfs/oscar.py。"""
from pathlib import Path

from core.overlay import SourceItem
from patches.device.s5l8960x.rootfs.model_files import OSCAR
from patches.system.ios16.rootfs import oscar
from patches.system.ios16.rootfs.common import personalized_preboot


class Oscar(oscar.Oscar):
    id = "rootfs.oscar"
    versions = ("ios16", "ios17")
    note = "oscard 与 M7 固件"
    firmware = OSCAR

    def items_for(self, ctx):
        # 系统卷里的那份由 model_files 放
        return (*self.items, SourceItem(source="derive:firmware", dest=f"{personalized_preboot(ctx)}/{OSCAR}", op="copy", depends_on_signing=False,
                                        mode=0o644, uid=0, gid=0))

    def derive(self, ctx, name, item):
        return str(Path(ctx.mount_rootfs(ctx.native)) / OSCAR)
