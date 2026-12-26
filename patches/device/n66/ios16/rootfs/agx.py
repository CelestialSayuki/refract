"""N66AP 图形用户态插件，跟随 display 选项。"""
import subprocess

from core import log
from core.patch import Patch
from ..impl.rootfs import agx


class Metal(Patch):
    id = agx.PATCH_ID
    layer = "rootfs"
    role = "overlay"
    feature = "display"
    requires = ("rootfs.n66_resources",)
    after = ("rootfs.n66_telephony",)
    note = "从 J71sAP 同版系统补齐 AGXG5P 所需的 AGXMetalA9 插件"
    checkpoint_version = agx.SHA256

    def apply(self, ctx, art=None):
        try:
            added = agx.deploy(ctx, agx.prepare(ctx))
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            log.die(f"N66 图形插件核对失败：{exc}")
        ctx.patch_reports[self.id] = {"added": added, "cdhash": agx.CDHASH}
        log.log("已安装并核对 AGXMetalA9" if added else "已核对 AGXMetalA9")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)
