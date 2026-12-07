"""iOS 13–15：N56 jetsam 表以同版本 N66 原厂表为底（16 见 patches/n56/ios16/rootfs/jetsam.py）。"""
import os
import plistlib

from core.patch import Patch
from patches.n56.shared.impl.rootfs.jetsam import PLIST, deploy


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15")
    requires = ("rootfs.n56_model_files",)
    after = ("rootfs.n56_model_files",)
    note = "N56 jetsam 表以同版本 N66 为底"

    def apply(self, ctx, art=None):
        from core.native_device import native_device
        with open(os.path.join(ctx.mount_rootfs("n66"), PLIST.format("N66")), "rb") as stream:
            base = plistlib.load(stream)
        mnt = "/mnt6"
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], mnt)
        ctx.patch_reports[self.id] = dict(n56_values=deploy(ctx.ssh, mnt, base, model=native_device(ctx).model))
