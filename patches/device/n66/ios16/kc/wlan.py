"""为 BCM4350 使用原机 IOKit 固件扩展。"""
from core import log
from core.patch import Patch


class Wlan(Patch):
    id = "kc.n66_wlan"
    layer = "kc"
    feature = "wifi"
    donor = "n66"
    requires = ("kc.j71s_clean", "dt.n66_wifi")
    after = ("kc.panic_log", "kc.n66_system_volume", "kc.n66_baseband", "kc.n66_audio", "kc.n66_vibration")
    last = True
    note = "N66 BCM4350 C2/C5 原厂 WLAN 固件扩展和 IOKit 驱动"

    def apply(self, ctx, art):
        from ..impl.kc import wlan
        ctx.wlan_input = art
        try:
            reserved = any(p.id in ("kc.n66_baseband", "kc.n66_audio", "kc.n66_vibration")
                           for p in ctx.patch_plan["kc"])
            out, checks = wlan.install(ctx.driver_work / "n66.raw", art, ctx.driver_work, reserved=reserved)
        except (KeyError, ValueError) as exc:
            log.die(f"N66 WLAN 扩展链接失败：{exc}")
        ctx.patch_reports[self.id] = {"source": self.donor, "bundle": wlan.NATIVE, "verified": checks}
        return out
