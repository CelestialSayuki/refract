"""N66AP 的集成传感器可能没有对应的 UI 模式包装器。"""
import subprocess

from core import log
from core.patch import Patch
from ..impl.rootfs import backboardd


class Backboardd(Patch):
    id = backboardd.PATCH_ID
    layer = "rootfs"
    role = "overlay"
    feature = "touch"
    requires = ("rootfs.n66_resources",)
    after = ("rootfs.n66_agx", "rootfs.n66_telephony")
    note = "触控匹配时过滤空的 HID 服务包装器，避免 backboardd 循环退出"
    checkpoint_version = backboardd.PATCHED_SHA256

    def apply(self, ctx, art=None):
        try:
            updated = backboardd.deploy(ctx)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            log.die(f"N66 backboardd 核对失败：{exc}")
        ctx.patch_reports[self.id] = {"updated": updated, "cdhash": backboardd.PATCHED_CDHASH}
        log.log("已更新并核对 backboardd" if updated else "已核对 backboardd")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)
