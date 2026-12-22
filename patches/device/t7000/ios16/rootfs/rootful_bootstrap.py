"""rootful：procursus CF1800 解到 System16 根（private/var 落 Data16），dropbear SSH。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import rootful
from patches.lib import ssh_access
from patches.device.t7000.ios16.rootfs._common import data, system


class RootfulBootstrap(Patch):
    id = "rootfs.rootful_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache", "dt.rootful_data")
    after = ("rootfs.finish", "rootfs.baseband_firmware")
    note = "CF1800 rootful bootstrap + dropbear"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = rootful.deploy(ctx.ssh, system(ctx), data(ctx), ssh_access.usb_only(ctx))
