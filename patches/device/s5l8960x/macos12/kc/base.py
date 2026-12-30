"""起始内核：J96 15.8.8 + KPlooshFinder 启动补丁 + 旧 SEP、旧 ANS 兼容 + 从原机 12.5.8 搬来的 A7 驱动。

几步都在这里做完：macOS 的内核步骤（xnu_sites、kc_sites）按搬完驱动的内核写地址。功放和触摸参数按机型取，见 kc/native_build.py。
"""
import os
import sys

from core.context import REPO
from patches.lib.epitaxy.show import run
from patches.shared.kc import base
from patches.system.ios15.kc.legacy_sep import LegacySep
from patches.system.ios15.kc.rtbuddy_legacy import RtbuddyLegacy


class Base(base.Base):
    id = "kc.base"
    note = "J96 15.8.8 + 启动补丁 + 旧 SEP / ANS 兼容 + A7 驱动"

    def apply(self, ctx, art=None):
        kernel = super().apply(ctx)
        for step in (LegacySep(), RtbuddyLegacy()):
            kernel = step.apply(ctx, kernel)
        return run([sys.executable, "-m", "patches.device.s5l8960x.kc.native_build", "15", "--input", str(kernel), ctx.wk("a7_kexts")],
                   cwd=REPO, env={**os.environ, "REFRACT_BOARD": ctx.t["device"]["id"]})
