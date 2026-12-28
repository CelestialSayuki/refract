"""rootless 越狱环境：palera1n 的 Procursus bootstrap + OpenSSH + Sileo，装在 /var/jb。上游包固定 SHA-256，见 upstream/。

15：包暂存在 System，Data 解锁后首次开机核对过卷再铺到 /var/jb（ios15/）。
16 起：装的时候直接解到 Data 的 jb/，每次开机跑 bootstrap-init.sh（ios16.py）。
"""
from copy import deepcopy

from core.patch import Patch
from patches.jailbreak.common import ssh_access
from patches.jailbreak.palera1n.rootfs.rootless_bootstrap import ios16
from patches.jailbreak.palera1n.rootfs.rootless_bootstrap.ios15 import package
from patches.jailbreak.palera1n.upstream import artifacts
from patches.system.ios16.rootfs.common import data


class RootlessBootstrap15(Patch):
    id = "rootfs.rootless_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    versions = ("ios15",)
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


class RootlessBootstrap16(Patch):
    id = "rootfs.rootless_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    versions = ("ios16",)
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache")
    after = ("rootfs.finish", "rootfs.baseband_firmware")
    note = "bootstrap-ssh → /var/jb，OpenSSH + Sileo 首次开机安装"

    def fetch(self, ctx):
        artifacts.fetch()

    def launchd_edit(self, ctx, cache):
        ios16.boot_job(cache)

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = ios16.deploy(ctx, ctx.ssh, data(ctx))
