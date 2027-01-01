"""剥掉 A7 用不到的驱动，清单见 native_build.py。"""
from patches.device.s5l8960x.kc.native_drivers import native_build
from patches.lib.kernel.step import KernelStep


class Strip(KernelStep):
    id = "kc.strip"
    versions = ("ios16", "ios17")
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy", "kc.boot_volumes", "kc.sks_rpc", "kc.sks_data", "kc.art_wait")
    note = "剥 A7 用不到的驱动"

    def build(self, ctx, source, work):
        return native_build(ctx, "--strip", "--input", source, work)
