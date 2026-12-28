"""A7 独有 kext（PMGR、CLPC、SmartIO、USB、PMU、显示、WLAN/基带、GPU…）移植进 13.7，紧跟在启动补丁后面。搬运要自己的进程（引擎一个进程只认一份移植配置）。"""
import os
import subprocess
import sys

from core.context import REPO
from patches.device.s5l8960x.kc import wifi_stats
from patches.lib.epitaxy.classes import port
from patches.lib.kernel.step import KernelStep


class NativeDrivers(KernelStep):
    id = "kc.native_drivers"
    after = ("kc.kernel64patcher", "kc.checkra1n")
    note = "A7 的驱动"

    def ahead(self, ctx):
        port.ahead("patches.device.s5l8960x.ios13.kc.native", REFRACT_BOARD=ctx.t["device"]["id"])

    def build(self, ctx, source, work):
        subprocess.run([sys.executable, "-m", "patches.lib.epitaxy.classes.family_port", "--input", str(wifi_stats.install(source, 13, work)), "--out", work], cwd=REPO, check=True,
                       env={**os.environ, "REFRACT_PORT": "patches.device.s5l8960x.ios13.kc.native", "REFRACT_BOARD": ctx.t["device"]["id"]})
        return dict(output_kernel=os.path.join(work, "kernelcache.ported.raw"))
