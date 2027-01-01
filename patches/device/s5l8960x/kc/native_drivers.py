"""A7 的驱动从原机 12.5.8 搬进 14～17（docs/j72/14.md、15-17.md）。搬运要自己的进程（引擎一个进程只认一份移植配置）。"""
import os
import sys

from core.context import REPO
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.show import run
from patches.lib.kernel.step import KernelStep


def native_build(ctx, *arguments):
    return dict(output_kernel=run([sys.executable, "-m", "patches.device.s5l8960x.kc.native_build", ctx.t["version"][3:], *map(str, arguments)],
                                  cwd=REPO, env={**os.environ, "REFRACT_BOARD": ctx.t["device"]["id"]}))


class NativeDrivers(KernelStep):
    id = "kc.native_drivers"
    versions = ("ios14", "ios15")
    after = ("kc.boot_volumes", "kc.checkra1n", "kc.legacy_sep", "kc.rtbuddy_legacy", "kc.paleinfo_runtime", "kc.palera1n", "kc.ssv_livefs")
    note = "A7 的驱动"

    def ahead(self, ctx):
        port.ahead(f"patches.device.s5l8960x.{ctx.t['version']}.kc.native", REFRACT_BOARD=ctx.t["device"]["id"])

    def build(self, ctx, source, work):
        return native_build(ctx, "--input", source, work)


class NativeDriversStripped(KernelStep):
    """16、17：先剥驱动（strip.py），按现有地址改完内核再扩容搬入；越狱两步在后面。"""
    id = "kc.native_drivers"
    versions = ("ios16", "ios17")
    requires = ("kc.base", "kc.strip")
    after = ("kc.lse_emul", "kc.apfs_unenc", "kc.pmu_null", "kc.scaler_a7", "kc.sandbox_builtin", "kc.sandbox_protobox", "kc.sandbox_platform",
             "kc.sandbox_collection", "kc.usb_device", "kc.launch_constraints")
    note = "扩容并搬入 A7 的驱动"

    def build(self, ctx, source, work):
        return native_build(ctx, "--stripped", "--input", source, work)
