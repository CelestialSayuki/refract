"""A7 的驱动从原机 12.5.8 搬进 14.8、15.8.8（docs/j72/14.md、15-17.md）。搬运要自己的进程（引擎一个进程只认一份移植配置）。"""
import os
import sys

from core.context import REPO
from core.patch import Patch
from patches.lib.epitaxy.show import run


class KcNativeDrivers(Patch):
    id = "kc.native_drivers"
    layer = "kc"
    feature = "core"
    versions = ("ios14", "ios15")
    requires = ("kc.base",)
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy", "kc.boot_volumes", "kc.checkra1n", "kc.ssv_livefs")
    note = "A7 的 19 个驱动"

    def apply(self, ctx, art):
        return run([sys.executable, "-m", "patches.device.s5l8960x.kc.native_build", ctx.t["version"][3:], "--input", str(art), ctx.wk("native_drivers")],
                   cwd=REPO, env={**os.environ, "REFRACT_BOARD": ctx.t["device"]["id"]})
