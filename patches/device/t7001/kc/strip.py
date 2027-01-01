"""剥掉 J81 用不到的驱动。精简清单按 N56 定的，这里列 J81 不一样的地方。"""
from patches.lib.kernel import strip
from patches.lib.kernel.step import KernelStep

DROP = ("com.apple.driver.AppleH7ADBE0", "com.apple.AGXG4P")   # A8 的显示和 GPU 驱动：和搬进来的 A8X 版类名相同，同时在会重复注册


class Strip(KernelStep):
    # 内屏驱动要用 IODisplayPortFamily，AppleANXDPTX 认设备树的 displayport、lpdp-phy
    keep = ("com.apple.iokit.IODisplayPortFamily", "com.apple.driver.AppleANXDPTX")
    after = ("kc.boot_volumes", "kc.sks_rpc", "kc.art_wait")
    note = "剥 J81 用不到的驱动"

    def build(self, ctx, source, work):
        return strip.build(source, work, keep=self.keep, drop=DROP)
