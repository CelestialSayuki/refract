"""iOS 16：底表是 System16 自带的 8 Plus（D21）表。合成规则见 patches.shared.rootfs.jetsam。"""
import plistlib

from core.patch import Patch
from patches.system.ios16.rootfs.common import device_model, system
from patches.shared.rootfs.jetsam import PLIST, deploy


def apply(rd, mnt, model):
    return deploy(rd, mnt, plistlib.loads(rd.sh(f'cat "{mnt}/{PLIST.format("D21")}"')),
                  model=model)


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.model_files",)
    after = ("rootfs.model_files",)
    note = "本机 jetsam 表以 D21 为底"

    def apply(self, ctx, art=None):
        model = device_model(ctx)
        ctx.patch_reports[self.id] = dict(model=model,
                                          values=apply(ctx.ssh, system(ctx), model))
