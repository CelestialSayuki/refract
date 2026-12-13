"""BCM4345B0/B1 firmware mappings for the J96 iOS 15 hashstore."""
from pathlib import Path

from core.patch import Patch
from patches.device.t7000.impl.kc.j96.wifi import adapt_wifi
from patches.device.t7000.impl.model import device_model


class Wifi(Patch):
    id = "kc.wifi"
    layer = "kc"
    feature = "wifi"
    scope = "version"
    requires = ("kc.j96_clean",)
    after = ("kc.touch", "kc.chestnut_kext", "kc.pinot_lcd", "kc.sn2400")
    note = "iOS15 BCM4345B0/B1 原生固件哈希、TRX 长度及 KASLR 指针映射"

    def apply(self, ctx, art):
        output = Path(ctx.wk("kc.wifi.raw"))
        # art, not a saved baseline: preceding drivers may already own padding.
        ctx.patch_reports[self.id] = adapt_wifi(
            art, Path(ctx.derived_root) / ctx.native / "firmware", output, model=device_model(ctx))
        return str(output)
