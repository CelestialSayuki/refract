"""checkra1n Loader 服务、binpack 工具、USB SSH 与 Cydia（System14）。"""
from core.patch import Patch
from patches.lib.jailbreak import cydia, ssh_access
from patches.system.ios14.impl.rootfs.checkra1n import prepare


class Checkra1nBootstrap(Patch):
    id = "rootfs.checkra1n_bootstrap"
    layer = "rootfs"
    role = "overlay"
    scope = "version"
    feature = "checkra1n"
    requires = ("rootfs.base_stream", "rootfs.launchd_cache")
    settings = ssh_access.SETTINGS
    note = "checkra1n 0.12.4 binpack + dropbear SSH（端口 44，iproxy 转发）+ Cydia"

    def fetch(self, ctx):
        cydia.download()

    def apply(self, ctx, art=None):
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        ctx.ssh.deploy_path(prepare(ctx)["root"], "/mnt6", uid=0, gid=0)
        cydia.install(ctx)
        ctx.ssh.sync()
