"""电源管理、充电、显示供电、面板、震动、音频驱动从原机 12.5.8 搬进来，触摸、串口换成原机的参数。

引擎会给驱动区扩容，原有驱动跟着挪位：按原版地址改内核的步骤都放在前面，Wi-Fi 在后面。
"""
from patches.device.t7000.kc import native_build
from patches.lib.epitaxy.classes import port
from patches.lib.kernel.step import KernelStep


class NativeDrivers(KernelStep):
    id = "kc.native_drivers"
    versions = ("ios14", "ios15")
    after = ("kc.boot_volumes", "kc.checkra1n", "kc.legacy_sep", "kc.rtbuddy_legacy", "kc.touchid", "kc.paleinfo_runtime",
             "kc.palera1n", "kc.ssv_livefs")
    note = "原机驱动：电源管理 D2186、充电 SN2400、显示供电 Chestnut、面板 Pinot、震动 DRV2604、音频 CS42L67（N61 的 13、14 不含音频）；触摸参数"

    def ahead(self, ctx):
        port.ahead("patches.device.t7000.kc.native", REFRACT_NATIVE=f"{ctx.native}-{ctx.t['version'][3:]}")

    def build(self, ctx, source, work):
        return dict(output_kernel=native_build.step(ctx, source, int(ctx.t["version"][3:])))
