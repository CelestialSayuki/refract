"""N66AP 的机型资源、Wi-Fi 和蓝牙分别核对与补齐。"""
from pathlib import Path

from core import log
from core.patch import Patch
from ..impl.rootfs import actuator, camera, stock_activation
from ..impl.rootfs.resources import bluetooth_inventory, inventory, reconcile, wifi_inventory


class _Resources:
    layer = "rootfs"
    role = "overlay"
    checkpoint_version = 1
    system_link = False

    def apply(self, ctx, art=None):
        files = self.files(ctx)
        added = reconcile(ctx, files, system_link=self.system_link)
        count = len(files) + int(self.system_link)
        ctx.patch_reports[self.id] = {"verified": count, "added": added}
        log.log(f"{self.note}，核对 {count} 项，补齐 {len(added)} 项")

    def validate_checkpoint(self, ctx):
        # System 可能被重新写入，旧断点不能证明文件仍在。
        self.apply(ctx)


class Resources(_Resources, Patch):
    id = "rootfs.n66_resources"
    requires = ("rootfs.jetsam",)
    checkpoint_version = 4
    system_link = True
    note = "N66AP 机型资源与启动服务"

    def files(self, ctx):
        return inventory(Path(ctx.mount_rootfs("n66")), ctx.install_images["os"])

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        try:
            restored = stock_activation.restore(ctx)
        except (OSError, ValueError) as exc:
            log.die(f"N66 原厂激活服务核对失败：{exc}")
        ctx.patch_reports[self.id]["mobileactivationd"] = "restored" if restored else "stock"
        if restored:
            log.log("已还原 D21 原厂激活服务")
        selected = {p.id for p in ctx.patch_plan["rootfs"]}
        if camera.PATCH_ID not in selected:
            camera.restore(ctx)
        if actuator.PATCH_ID not in selected:
            if actuator.deploy(ctx, enabled=False):
                log.log("振动未选，已恢复 D21 原版 VirtualAudio")


class Actuator(Patch):
    id = actuator.PATCH_ID
    layer = "rootfs"
    role = "overlay"
    feature = "vibration"
    requires = ("rootfs.n66_resources", "kc.n66_vibration")
    checkpoint_version = actuator.PATCHED_SHA256 + "-mediaexperience-1"
    note = "N66 VirtualAudio 马达、音频路由与 MediaExperience 震动规则和波形"
    tc_tracks_checkpoint = True

    def apply(self, ctx, art=None):
        files = actuator.sound_files(Path(ctx.mount_rootfs("n66")), ctx.install_images["os"])
        added = reconcile(ctx, files, system_link=False)
        updated = actuator.deploy(ctx, enabled=True)
        ctx.patch_reports[self.id] = dict(updated=updated, added=added, cdhash=actuator.PATCHED_CDHASH)
        action = "已更新" if updated else "已核对"
        log.log(f"{action} N66 VirtualAudio 马达与音频路由，MediaExperience 补齐 {len(added)} 项")

    def validate_checkpoint(self, ctx):
        self.apply(ctx)


class Wifi(_Resources, Patch):
    id = "rootfs.n66_wifi"
    feature = "wifi"
    requires = ("dt.n66_wifi",)
    after = ("rootfs.n66_resources",)
    note = "Wi-Fi 与 AWDL 驱动、DriverKit 缓存及 BCM4350 固件"

    def files(self, ctx):
        return wifi_inventory(Path(ctx.mount_rootfs("n66")), ctx.install_images["os"], ctx.install_images["cryptex_os"])


class Bluetooth(_Resources, Patch):
    id = "rootfs.n66_bluetooth"
    feature = "bluetooth"
    after = ("rootfs.n66_resources",)
    note = "D21 蓝牙服务 BlueTool 和 bluetoothd"

    def files(self, ctx):
        return bluetooth_inventory(ctx.install_images["os"])
