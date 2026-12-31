"""起始内核：J96 14.8 + KPlooshFinder 与 checkra1n 的启动补丁 + 旧 SEP、旧 ANS 兼容 + 从原机 12.5.8 搬来的 A7 驱动，和这台的 iPadOS 14.8 相同。

几步都在这里做完：后面的步骤（kc_sites）按搬完驱动的内核写地址。功放和触摸参数按机型取，见 device/s5l8960x/kc/native_build.py。
"""
import os
import sys

from core.context import REPO
from patches.device.s5l8960x.kc.scaler_colors import KcScalerColors
from patches.jailbreak.checkra1n.ios14.kc.checkra1n import Checkra1n
from patches.lib.epitaxy.show import run
from patches.shared.kc import base
from patches.system.ios14.kc.boot_volumes import BootVolumes
from patches.system.ios14.kc.legacy_sep import LegacySep
from patches.system.ios14.kc.rtbuddy_legacy import RtbuddyLegacy


class Base(base.Base):
    id = "kc.base"
    note = "J96 14.8 + 启动补丁 + 旧 SEP / ANS 兼容 + A7 驱动"

    def apply(self, ctx, art=None):
        kernel = super().apply(ctx)
        for step in (Checkra1n(), LegacySep(), RtbuddyLegacy(), BootVolumes()):
            kernel = step.apply(ctx, kernel)
        kernel = run([sys.executable, "-m", "patches.device.s5l8960x.kc.native_build", "14", "--input", str(kernel), ctx.wk("a7_kexts")],
                     cwd=REPO, env={**os.environ, "REFRACT_BOARD": ctx.t["device"]["id"]})
        return KcScalerColors().apply(ctx, kernel)
