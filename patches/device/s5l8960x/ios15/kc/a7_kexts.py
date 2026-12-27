"""A7 的驱动从原机 12.5.8 搬进 15.8.8（docs/j72/15-17.md）。搬运要自己的进程（引擎一个进程只认一份移植配置）。"""
import os
import sys

from core.context import REPO
from core.patch import Patch
from patches.lib.epitaxy.show import run


class KcA7Kexts(Patch):
    id = "kc.a7_kexts"
    layer = "kc"
    feature = "core"
    scope = "version"
    requires = ("kc.j96_clean",)
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy", "kc.boot_volumes", "kc.ssv_livefs")
    note = "J72 的 19 个驱动搬进 15.8.8 KC，未上机"

    def apply(self, ctx, art):
        return run([sys.executable, "-m", "patches.device.s5l8960x.impl.kc.native_build", "15", "--input", str(art), ctx.wk("a7_kexts")],
                   cwd=REPO, env={**os.environ, "REFRACT_BOARD": ctx.t["device"]["id"]})
