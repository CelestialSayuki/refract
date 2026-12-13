"""B1 Wi-Fi 固件映射。"""
from pathlib import Path
from core.patch import Patch
from patches.device.t7000.impl.model import hw
from patches.device.t7000.ios14.impl.kc.hardware import adapt_wifi


class Wifi(Patch):
    id = "kc.wifi"
    layer = "kc"
    feature = "wifi"
    requires = ("kc.j96_clean",)
    after = ("kc.touch", "kc.chestnut_kext", "kc.sn2400")
    note = "B1 Wi-Fi 固件映射"

    def apply(self, ctx, art):
        output = Path(ctx.wk("kc.wifi.raw"))
        ctx.patch_reports[self.id] = adapt_wifi(
            art, Path(ctx.derived_root) / ctx.native / "firmware", output,
            hw(ctx).WIFI_PREFIX)
        return str(output)
