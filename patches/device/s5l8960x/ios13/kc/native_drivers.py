"""A7 独有 kext（PMGR、CLPC、SmartIO、USB、PMU、显示、WLAN/基带、GPU…）移植进 KC。搬运要自己的进程（引擎一个进程只认一份移植配置）。"""
import os
import subprocess
import sys

from core.context import REPO
from core.patch import Patch
from patches.device.s5l8960x.kc import wifi_stats


class KcNativeDrivers(Patch):
    id = "kc.native_drivers"
    layer = "kc"
    feature = "core"
    scope = "version"
    requires = ()
    note = "A7 独有 kext（12.5.8）合成进 13.7 KC"

    def apply(self, ctx, art):
        out = ctx.wk("native_drivers")
        subprocess.run([sys.executable, "-m", "patches.lib.epitaxy.classes.family_port", "--input", str(wifi_stats.install(art, 13, out)), "--out", out], cwd=REPO, check=True,
                       env={**os.environ, "REFRACT_PORT": "patches.device.s5l8960x.kc.native13", "REFRACT_BOARD": ctx.t["device"]["id"]})
        return os.path.join(out, "kernelcache.ported.raw")
