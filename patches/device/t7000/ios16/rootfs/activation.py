"""激活 UIK 改用 SEA 引用密钥（实现见 patches/device/t7000/ios16/impl/rootfs/activation.py）。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import activation
from patches.device.t7000.ios16.rootfs._common import system


class Activation(Patch):
    id = "rootfs.activation"
    layer = "rootfs"
    role = "overlay"
    feature = "sep"
    requires = ("rootfs.base_stream",)
    note = "激活 UIK 改用 SEA 引用密钥"

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = activation.build()
        activation.deploy(ctx.ssh, system(ctx))
