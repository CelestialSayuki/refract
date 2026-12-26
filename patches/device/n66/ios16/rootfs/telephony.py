"""在独立 System 的 D21 SystemOS 上补回 N66AP 基带机型项。"""
from core import log
from core.patch import Patch
from patches.device.s8000.ios16.impl.rootfs.images import mount_image
from ..impl.rootfs import telephony


class Telephony(Patch):
    id = telephony.PATCH_ID
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.n66_resources",)
    note = "补回 N66AP 的 Mav13 机型辨识，保留 GPS 与迁移服务设置"
    checkpoint_version = telephony.PATCHED_SHA256

    def apply(self, ctx, art=None):
        if ctx.t["name"] != "n66-ios16" or ctx.t["build"] != "20H392":
            log.die("N66 基带机型表仅适用于 n66-ios16 20H392")
        try:
            changes = telephony.plan(mount_image(ctx, "cryptex_os"))
            updated = telephony.deploy(ctx, changes)
        except (OSError, ValueError) as exc:
            log.die(f"N66 基带机型表核对失败：{exc}")
        ctx.patch_reports[self.id] = {"updated": updated, "cdhash": telephony.PATCHED_CDHASH}
        log.log("N66AP Mav13 机型表已更新，请配合本次启动包使用" if updated else "N66AP Mav13 机型表已核对")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)
