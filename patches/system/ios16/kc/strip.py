"""剥掉设备用不到的 tvOS 驱动，给沙盒数据和搬进来的驱动腾地方（清单见 patches/lib/kernel/strip.py）。

按内容或现有地址改内核的步骤都排在前面。
"""
from patches.lib.kernel import strip
from patches.lib.kernel.step import KernelStep


class Strip(KernelStep):
    id = "kc.strip"
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy", "kc.boot_volumes", "kc.sks_rpc", "kc.sks_data", "kc.art_wait")
    note = "剥 tvOS 专用 kext 腾空间"

    def build(self, ctx, source, work):
        return strip.build(source, work)
