"""S8000 iOS 16 驱动注册。requires 描述硬依赖，after 只约束已选步骤。"""
from core.patch import Patch


class BootVolumes(Patch):
    id = "kc.boot_volumes"
    layer = "kc"
    requires = ("kc.j71s_clean",)
    note = "J71sAP APFS 2142 从设备树读取 System/Data 路径"

    def apply(self, ctx, art):
        from ..impl.kc.boot_volumes import apply
        return apply(ctx, art, self.id)


class HsicMatch(Patch):
    id = "kc.hsic_match"
    layer = "kc"
    requires = ("kc.j71s_clean",)
    after = ("kc.boot_volumes", "kc.pmu", "kc.n66_tristar")
    note = "仅在提供 function-hsic_ready 的平台上匹配 iPad HSIC 基带驱动"

    def apply(self, ctx, art):
        from ..impl.kc import hsic_match
        return hsic_match.apply(ctx, art, self.id)


class Layout(Patch):
    id = "kc.layout"
    layer = "kc"
    feature = "display"
    requires = ("kc.n66_tristar",)
    after = ("kc.hsic_match",)
    note = "压紧预链接字符串，保留全部原有驱动及其 Mach-O 头"

    def apply(self, ctx, art):
        from ..impl.kc import layout
        return layout.apply(ctx, art, self.id)


class Display(Patch):
    layer = "kc"
    id = "kc.display"
    feature = "display"
    donor = "d21"
    requires = ("kc.layout",)
    bundles = ("AppleChestnutDisplayPMU", "ApplePinotLCD")
    note = "Chestnut 显示供电、Pinot LCD 与原生双路背光"

    def apply(self, ctx, art):
        from ..impl.kc import port_panel
        return port_panel.apply(ctx, art, self)


class Charger(Patch):
    layer = "kc"
    id = "kc.charging"
    feature = "charging"
    donor = "n66"
    requires = ("kc.layout",)
    after = ("kc.display",)
    bundles = ("AppleSN2400Charger",)
    note = "原机 SN2400，保留 HDQ 电量计和 TriStar"

    def apply(self, ctx, art):
        from ..impl.kc import port_sn2400
        return port_sn2400.apply(ctx, art, self)


class Touch(Patch):
    id = "kc.touch"
    build_revision = 2
    donor = "n66"
    layer = "kc"
    feature = "touch"
    requires = ("kc.display",)
    after = ("kc.charging",)
    note = "按启动时的面板名称选择 N66 原厂 C1F5C,1 或 C1F5C,2"

    def apply(self, ctx, art):
        from ..impl.kc import touch_personality
        return touch_personality.apply(ctx, art)
