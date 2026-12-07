"""iOS 15 tweak 注入：systemhook（DYLD_INTERPOSE 传播）+ launchd 弱加载 + ellekit。

实现见 patches/system/ios15/impl/rootfs/tweaks.py。rootless/rootful 各一门控，均在
rootless/rootful_bootstrap 之后、set_roles（卸载卷）之前。--safe-mode 时 systemhook 惰性。
"""
from core.patch import Patch
from patches.system.ios15.impl.rootfs import tweaks


class TweaksRootless(Patch):
    id = "rootfs.tweaks"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    scope = "version"
    requires = ("rootfs.rootless_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootless_bootstrap",)
    note = "systemhook tweak 注入（DYLD_INTERPOSE）+ launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = tweaks.deploy(ctx, "rootless")


class TweaksRootful(Patch):
    id = "rootfs.tweaks_rootful"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    scope = "version"
    requires = ("rootfs.rootful_bootstrap", "rootfs.launchd_cache")
    after = ("rootfs.rootful_bootstrap",)
    note = "rootful systemhook tweak 注入 + launchd 弱加载 + ellekit"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = tweaks.deploy(ctx, "rootful")
