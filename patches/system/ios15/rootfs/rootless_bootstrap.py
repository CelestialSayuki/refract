"""15 的 rootless 越狱环境：官方 Procursus CF1800 bootstrap 暂存在 System，Data 解锁后首次开机铺到 /var/jb。"""
from copy import deepcopy

from core.patch import Patch
from patches.lib.jailbreak import ssh_access
from patches.system.ios15.rootfs.rootless import package


class RootlessBootstrap(Patch):
    id = "rootfs.rootless_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache")
    after = ("rootfs.finish", "rootfs.launchd_cache")
    note = "官方 CF1800 bootstrap 与 arm64 工具，首次开机铺到 /var/jb"

    def prepare(self, ctx):
        return package.prepare(ctx)

    def signing_inputs(self, ctx):
        return {"paths": [row["path"] for row in package.prepare(ctx)["signing_records"]]}

    def launchd_edit(self, ctx, cache):
        cache["LaunchDaemons"][package.DAEMON] = deepcopy(package.prepare(ctx)["daemons"][package.DAEMON])

    def apply(self, ctx, art=None):
        package.deploy(ctx, package.prepare(ctx))
