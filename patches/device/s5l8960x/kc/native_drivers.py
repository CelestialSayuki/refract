"""A7 的驱动从原机 12.5.8 搬进 14.8、15.8.8（docs/j72/14.md、15-17.md）。搬运要自己的进程（引擎一个进程只认一份移植配置）。"""
import os
import sys

from core.context import REPO
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.show import run
from patches.lib.kernel.step import KernelStep


class NativeDrivers(KernelStep):
    id = "kc.native_drivers"
    versions = ("ios14", "ios15")
    after = ("kc.boot_volumes", "kc.checkra1n", "kc.legacy_sep", "kc.rtbuddy_legacy", "kc.paleinfo_runtime", "kc.palera1n", "kc.ssv_livefs")
    note = "A7 的驱动"

    def ahead(self, ctx):
        port.ahead(f"patches.device.s5l8960x.{ctx.t['version']}.kc.native", REFRACT_BOARD=ctx.t["device"]["id"])

    def build(self, ctx, source, work):
        return dict(output_kernel=run([sys.executable, "-m", "patches.device.s5l8960x.kc.native_build", ctx.t["version"][3:], "--input", str(source), work],
                                      cwd=REPO, env={**os.environ, "REFRACT_BOARD": ctx.t["device"]["id"]}))
