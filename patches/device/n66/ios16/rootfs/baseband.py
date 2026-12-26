"""N66AP 的基带应用于目标 System，沿用原机个性化固件。"""
from pathlib import Path
from core import log
from core.patch import Patch
from ..impl.rootfs import baseband


class Baseband(Patch):
    id = "rootfs.n66_baseband"
    layer = "rootfs"
    role = "overlay"
    feature = "baseband"
    requires = ("rootfs.n66_telephony", "kc.n66_baseband")
    note = "Mav13 12.00.00、原机个性化文件、factorydata 和运营商配置"
    checkpoint_version = 1

    def apply(self, ctx, art=None):
        try:
            files, carriers = baseband.inventory(Path(ctx.mount_rootfs("n66")), ctx.install_images["os"])
            baseband.deploy(ctx, files, carriers)
        except (ValueError, OSError) as exc:
            log.die(f"N66 基带固件核对失败：{exc}")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)
