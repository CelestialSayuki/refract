"""15 的 rootful 越狱环境：官方 Procursus CF1800，先核对卷再铺到 System 和 Data，首次开机由核对程序确认没装错卷后跑 dpkg / apt。

SSH 用 checkra1n 自带的 dropbear。16 直接解到两个卷，见 ios16。
"""
from copy import deepcopy

from core.patch import Patch
from patches.jailbreak.palera1n.ios15.rootfs.rootful_bootstrap import package
from patches.jailbreak.palera1n.upstream import artifacts


class RootfulBootstrap(Patch):
    id = "rootfs.rootful_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    requires = ("rootfs.finish", "rootfs.launchd_cache", "dt.rootful_data", "kc.ssv_livefs")
    after = ("rootfs.finish", "rootfs.launchd_cache")
    note = "官方 rootful CF1800：写进 System 的 /usr、/Library、/Applications，首次开机跑 dpkg / apt"

    def fetch(self, ctx):
        artifacts.fetch_rootful()

    def prepare(self, ctx):
        return package.prepare(ctx)

    def signing_inputs(self, ctx):
        return {"paths": [row["path"] for row in package.prepare(ctx)["signing_records"]]}

    def launchd_edit(self, ctx, cache):
        cache["LaunchDaemons"][package.DAEMON] = deepcopy(package.prepare(ctx)["daemons"][package.DAEMON])

    def apply(self, ctx, art=None):
        package.deploy(ctx, package.prepare(ctx))
