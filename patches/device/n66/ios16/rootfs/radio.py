"""基带选项变更时同步 CommCenter 机型表，包括关闭后恢复原版。"""
from core import log
from core.patch import Patch
from patches.device.s8000.ios16.impl.rootfs.images import mount_image
from ..impl.rootfs import radio, telephony


class Radio(Patch):
    id = radio.PATCH_ID
    layer = "rootfs"
    role = "overlay"
    requires = (telephony.PATCH_ID,)
    after = ("rootfs.n66_baseband",)
    checkpoint_version = radio.PATCHED_SHA256
    note = "按基带选项同步 N66 的 CommCenter Mav13 手机配置"

    def apply(self, ctx, art=None):
        enabled = any(p.id == "rootfs.n66_baseband" for p in ctx.patch_plan["rootfs"])
        try:
            changes = radio.plan(mount_image(ctx, "cryptex_os"))
            updated = telephony.deploy(ctx, changes, profile=radio, restore=not enabled)
        except (OSError, ValueError) as exc:
            log.die(f"N66 CommCenter 机型表核对失败：{exc}")
        ctx.patch_reports[self.id] = dict(enabled=enabled, updated=updated)
        log.log("N66 CommCenter 已核对 Mav13 手机配置" if enabled else "基带未选，CommCenter 已核对原版")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)
