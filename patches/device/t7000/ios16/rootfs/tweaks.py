"""tweak 注入：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载 + ellekit 运行时。

实现见 patches/device/t7000/ios16/impl/rootfs/tweaks.py。rootless/rootful 各一个门控。
--safe-mode（refract_safe=1）时 systemhook 惰性，可进系统卸问题 tweak。
"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import tweaks
from patches.device.t7000.ios16.rootfs._common import data, system


class TweaksRootless(Patch):
    id = "rootfs.tweaks"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    note = "systemhook tweak 注入（DYLD_INTERPOSE）+ launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = tweaks.deploy(ctx, ctx.ssh, system(ctx), data(ctx), "rootless")


class TweaksRootful(Patch):
    id = "rootfs.tweaks_rootful"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    requires = ("rootfs.rootful_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootful_bootstrap",)
    note = "rootful systemhook tweak 注入 + launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = tweaks.deploy(ctx, ctx.ssh, system(ctx), data(ctx), "rootful")
