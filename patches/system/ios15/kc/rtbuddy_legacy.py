"""ANS：保留 N56 原机 ANS 固件，让 15.8.8 的 RTBuddy 讲旧协议（0xA 握手、旧端点表）。"""
from core.patch import Patch
from patches.shared.impl.kc.rtbuddy_legacy import build


class AnsRTBuddy(Patch):
    id = "kc.rtbuddy_legacy"
    layer = "kc"
    feature = "core"
    scope = "version"
    requires = ("kc.j96_clean",)
    after = ("kc.legacy_sep",)
    note = "N56 原生 ANS 固件：RTBuddy 0xA 握手、旧端点与休眠恢复"

    def apply(self, ctx, art):
        ctx.patch_reports[self.id] = report = build(art, ctx.wk("rtbuddy"), "ios15")
        return report["output_kernel"]
