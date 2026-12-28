"""15 的 rootless 越狱环境：palera1n 的 Procursus bootstrap + OpenSSH + Sileo。包暂存在 System，Data 解锁后首次开机核对过卷再铺到 /var/jb。

上游包固定 SHA-256，见 jailbreak/palera1n/upstream。16 起直接装到 Data，见 ios16。
"""
from copy import deepcopy

from core.patch import Patch
from patches.jailbreak.common import ssh_access
from patches.jailbreak.palera1n.ios15.rootfs.rootless_bootstrap import package
from patches.jailbreak.palera1n.upstream import artifacts


class RootlessBootstrap(Patch):
    id = "rootfs.rootless_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache")
    after = ("rootfs.finish", "rootfs.launchd_cache")
    note = "官方 CF1800 bootstrap 与 arm64 工具，首次开机铺到 /var/jb"

    def fetch(self, ctx):
        artifacts.fetch()

    def prepare(self, ctx):
        return package.prepare(ctx)

    def signing_inputs(self, ctx):
        return {"paths": [row["path"] for row in package.prepare(ctx)["signing_records"]]}

    def launchd_edit(self, ctx, cache):
        cache["LaunchDaemons"][package.DAEMON] = deepcopy(package.prepare(ctx)["daemons"][package.DAEMON])

    def apply(self, ctx, art=None):
        package.deploy(ctx, package.prepare(ctx))
