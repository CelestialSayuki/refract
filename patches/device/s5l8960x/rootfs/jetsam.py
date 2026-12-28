"""J72 的 jetsam 表：以同版本 J81（同为 2048x1536 的 iPad）原厂表为底，套上本机 1 GB 内存的几项（对照 N56 的 rootfs.jetsam）。"""
import os
import plistlib

from core.patch import Patch
from patches.shared.model import device_model
from patches.shared.rootfs.jetsam import PLIST, deploy


class Jetsam(Patch):
    id = "rootfs.jetsam"
    versions = ("ios13", "ios14", "ios15")
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    scope = "version"
    requires = ("rootfs.model_files",)
    after = ("rootfs.model_files",)
    note = "J72 jetsam 表以同版本 J81 为底"

    def apply(self, ctx, art=None):
        with open(os.path.join(ctx.mount_rootfs("j96"), PLIST.format("J81")), "rb") as stream:
            base = plistlib.load(stream)
        mnt = "/mnt6"
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], mnt)
        ctx.patch_reports[self.id] = dict(native_values=deploy(ctx.ssh, mnt, base, model=device_model(ctx)))
