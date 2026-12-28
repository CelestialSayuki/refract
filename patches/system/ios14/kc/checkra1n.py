"""离线 KPF + kerninfo offsetcache（J96 18H17）。"""
from core.patch import Patch
from patches.shared.kc import checkra1n


class KcCheckra1n(Patch):
    id = "kc.checkra1n"
    layer = "kc"
    role = "transform"
    feature = "checkra1n"
    requires = ("kc.base",)
    note = "KPF 特征补丁 + bsd_init kerninfo shellcode"

    def apply(self, ctx, art=None):
        return checkra1n.build(ctx, ctx.wk("kc.stock.raw"), art, "ios14")     # KPF 要在未处理的原版内核上匹配
