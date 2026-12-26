"""电源管理、充电、显示供电、面板、震动、音频驱动从原机 12.5.8 搬进来，触摸、串口换成原机的参数。放在其他步骤前面：后面的步骤都按内容或现有地址找位置。"""
from core.patch import Patch
from patches.device.t7000.impl.kc import native_build


class KcNativeDrivers(Patch):
    id = "kc.native_drivers"
    layer = "kc"
    feature = "core"
    scope = "version"
    requires = ("kc.j96_clean",)
    note = "原机驱动：电源管理 D2186、充电 SN2400、显示供电 Chestnut、面板 Pinot、震动 DRV2604、音频 CS42L67（N61 的 13、14 不含音频）；触摸参数"

    def apply(self, ctx, art):
        return native_build.step(ctx, art, 13)
