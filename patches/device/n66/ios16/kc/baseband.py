"""N66 使用 PCIe Mav13，沿用 J71s 的 AppleIPAppender。"""
from core import log
from core.patch import Patch


class Baseband(Patch):
    id = "kc.n66_baseband"
    layer = "kc"
    feature = "baseband"
    donor = "d21"
    requires = ("kc.hsic_match", "kc.panic_log", "dt.n66_pcie")
    after = ("kc.n66_system_volume",)
    last = True
    note = "N66 AppleBasebandN71 + 20H392 PCIe、MAV 控制和数据接口"

    def apply(self, ctx, art):
        from ..impl.kc import baseband
        ctx.baseband_input = art
        try:
            return baseband.install(ctx, art, self.id)
        except (ValueError, KeyError) as exc:
            log.die(f"N66 PCIe 基带驱动构建失败：{exc}")
