"""rootless tweak 注入：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载 + ellekit 运行时。

实现见 patches/n56/ios16/impl/rootfs/tweaks.py。--safe-mode 时 systemhook 惰性。
"""
from core.patch import Patch
from patches.n56.ios16.impl.rootfs import tweaks
from patches.n56.ios16.rootfs._common import data, system


class Tweaks(Patch):
    id = "rootfs.tweaks"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    note = "systemhook tweak 注入（DYLD_INTERPOSE）+ launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = tweaks.deploy(ctx, ctx.ssh, system(ctx), data(ctx))
