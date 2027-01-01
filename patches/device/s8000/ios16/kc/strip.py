"""去掉 iPad 上由搬进来的驱动顶替的两个：基带（N61，和原机的 N71 同名类重复注册）和音频编解码。"""
from patches.lib.kernel import strip
from patches.lib.kernel.step import KernelStep

DROP = ("com.apple.driver.AppleBasebandN61", "com.apple.driver.AppleCS42L81Audio")


class Strip(KernelStep):
    id = "kc.strip"
    after = ("kc.boot_volumes", "kc.root_auth", "kc.sep_credential", "kc.pmu")
    note = "去掉由原机驱动顶替的 iPad 驱动"

    def build(self, ctx, source, work):
        return strip.build(source, work, optional=False, drop=DROP, remove={})
