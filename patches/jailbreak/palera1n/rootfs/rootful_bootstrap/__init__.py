"""rootful 越狱环境：官方 Procursus CF1800 铺在 System 和 Data 上，首次开机跑 dpkg / apt；SSH 用 checkra1n 自带的 dropbear。

15：先核对卷再铺，首次开机由核对程序确认没装错卷（ios15/）；16：直接按落点拆成两份解到两个卷（ios16.py）。
"""
from copy import deepcopy

from core.patch import Patch
from patches.jailbreak.common import ssh_access
from patches.jailbreak.palera1n.rootfs.rootful_bootstrap import ios16
from patches.jailbreak.palera1n.rootfs.rootful_bootstrap.ios15 import package
from patches.jailbreak.palera1n.upstream import artifacts
from patches.system.ios16.rootfs.common import data, system


def fetch():
    artifacts.fetch()                              # binpack（工具、tweak 注入）在 rootless 那份清单里
    artifacts.fetch(artifacts.ROOTFUL_PROFILE)


class RootfulBootstrap15(Patch):
    id = "rootfs.rootful_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    versions = ("ios15",)
    requires = ("rootfs.finish", "rootfs.launchd_cache", "dt.rootful_data", "kc.ssv_livefs")
    after = ("rootfs.finish", "rootfs.launchd_cache")
    note = "官方 rootful CF1800：写进 System 的 /usr、/Library、/Applications，首次开机跑 dpkg / apt"

    def fetch(self, ctx):
        fetch()

    def prepare(self, ctx):
        return package.prepare(ctx)

    def signing_inputs(self, ctx):
        return {"paths": [row["path"] for row in package.prepare(ctx)["signing_records"]]}

    def launchd_edit(self, ctx, cache):
        cache["LaunchDaemons"][package.DAEMON] = deepcopy(package.prepare(ctx)["daemons"][package.DAEMON])

    def apply(self, ctx, art=None):
        package.deploy(ctx, package.prepare(ctx))


class RootfulBootstrap16(Patch):
    id = "rootfs.rootful_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    versions = ("ios16",)
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache", "dt.rootful_data")
    after = ("rootfs.finish", "rootfs.baseband_firmware")
    note = "CF1800 rootful bootstrap + dropbear"

    def fetch(self, ctx):
        fetch()

    def launchd_edit(self, ctx, cache):
        ios16.boot_job(cache)

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = ios16.deploy(ctx, ctx.ssh, system(ctx), data(ctx))
