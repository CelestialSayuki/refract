"""launchd 任务缓存：运动协处理器和越狱的任务要登记进去才会启动。"""
from core.patch import Patch
from patches.device.t7000.impl.rootfs import launchd_cache


class LaunchdCache(Patch):
    id = "rootfs.launchd_cache"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "launchd 任务缓存：加运动协处理器和 checkra1n"

    def apply(self, ctx, art=None):
        launchd_cache.deploy(ctx)
