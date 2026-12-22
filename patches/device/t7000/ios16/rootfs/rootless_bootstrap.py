"""rootless：procursus bootstrap-ssh 解到 Data16 的 /var/jb，SSH 密钥、静态 paleinfo、开机初始化脚本。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import bootstrap
from patches.lib import ssh_access
from patches.device.t7000.ios16.rootfs._common import data


class RootlessBootstrap(Patch):
    id = "rootfs.rootless_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache")
    after = ("rootfs.finish", "rootfs.baseband_firmware")
    note = "bootstrap-ssh → /var/jb，OpenSSH + Sileo 首次开机安装"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = bootstrap.deploy(ctx, ctx.ssh, data(ctx))
