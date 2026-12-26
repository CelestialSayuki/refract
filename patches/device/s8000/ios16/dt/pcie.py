"""N66AP 的 S8000 PCIe 平台匹配。"""
from core.patch import Patch
from patches.device.s8000.impl.dt.n66_platform import configure_pcie
from ._common import edit


class Pcie(Patch):
    id = "dt.n66_pcie"
    layer = "dt"
    requires = ("dt.base",)
    after = ("dt.platform",)
    note = "补齐三个 PCIe 桥的 iOS 16 匹配名"

    def apply(self, ctx, art):
        output, added = edit(ctx, art, "pcie", lambda tree: configure_pcie(tree, wifi=False))
        ctx.patch_reports[self.id] = {"added": added}
        return output


class Wifi(Patch):
    id = "dt.n66_wifi"
    layer = "dt"
    feature = "wifi"
    requires = ("dt.n66_pcie",)
    note = "为 WLAN 桥和设备补齐板载标记"

    def apply(self, ctx, art):
        output, added = edit(ctx, art, "wifi", configure_pcie)
        ctx.patch_reports[self.id] = {"added": added}
        return output
