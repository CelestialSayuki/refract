"""System16 launchd 缓存注入开机任务：越狱 bootstrap（rootless / rootful）与 oscard（motion）。"""
from core.jailbreak_mode import selected_mode
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import launchd_cache
from patches.device.t7000.ios16.rootfs._common import system


class LaunchdCache(Patch):
    id = "rootfs.launchd_cache"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.oscar",)
    note = "launchd 缓存注入 bootstrap / oscard 任务并重签"

    def apply(self, ctx, art=None):
        features = ctx.t["features"]
        mode = selected_mode(ctx.t) if {"rootless", "rootful"} & set(features) else None
        launchd_cache.deploy(ctx.ssh, system(ctx), mode, "motion" in features)
        ctx.patch_reports[self.id] = dict(bootstrap=mode, oscard="motion" in features)
