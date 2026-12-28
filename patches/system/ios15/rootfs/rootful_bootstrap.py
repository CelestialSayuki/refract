"""15 的 rootful 越狱环境：官方 Procursus CF1800 直接铺在独立的 System15 / Data15 上，首次开机跑 dpkg / apt。"""
from copy import deepcopy

from core.patch import Patch
from patches.system.ios15.rootfs.rootful import package


class RootfulBootstrap(Patch):
    id = "rootfs.rootful_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    requires = ("rootfs.finish", "rootfs.launchd_cache", "dt.rootful_data", "kc.ssv_livefs")
    after = ("rootfs.finish", "rootfs.launchd_cache")
    note = "官方 rootful CF1800：写进 System 的 /usr、/Library、/Applications，首次开机跑 dpkg / apt"

    def prepare(self, ctx):
        return package.prepare(ctx)

    def signing_inputs(self, ctx):
        return {"paths": [row["path"] for row in package.prepare(ctx)["signing_records"]]}

    def launchd_edit(self, ctx, cache):
        cache["LaunchDaemons"][package.DAEMON] = deepcopy(package.prepare(ctx)["daemons"][package.DAEMON])

    def apply(self, ctx, art=None):
        package.deploy(ctx, package.prepare(ctx))
