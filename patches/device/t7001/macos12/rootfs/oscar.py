"""搬 iPadOS 的 oscard 与 M8 固件，让加速度计等传感器起来（自动旋转的前置）。"""
from core.patch import Patch


class Oscar(Patch):
    id = "rootfs.oscard"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    note = "iPadOS 15.8.8 的 oscard、Oscar 固件（coremotion-oscar2-ipad5b）与启动项"

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.oscar import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.oscar import build
        root, _ = build(ctx)
        ctx.installation.mount_system()
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        ctx.ssh.sync()
