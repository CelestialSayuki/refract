"""Wi-Fi 固件哈希表换成原机 B1 固件的。"""
from core.patch import Patch
from patches.device.t7000.impl.kc import wifi


class Wifi(Patch):
    id = "kc.wifi"
    layer = "kc"
    feature = "wifi"
    scope = "version"
    requires = ("kc.j96_clean",)
    after = ("kc.native_drivers",)
    note = "Wi-Fi B1 固件适配"

    def apply(self, ctx, art):
        return wifi.build(ctx, art, ctx.native_firmware("wifi"))
