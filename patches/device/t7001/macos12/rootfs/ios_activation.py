"""并列搬 iPadOS 的 mobileactivationd（真激活这台 iPad），不替换 macOS 自带的守护进程。"""
from core.patch import Patch


class IosActivation(Patch):
    id = "rootfs.ios_activation"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    note = "iPadOS 15.8.8 的 mobileactivationd 并列改名搬来（com.refract.ios.activationd，按需启动）"

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.ios_activation import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.ios_activation import cdhashes, install
        from patches.system.macos12.impl.rootfs import deployed
        ctx.installation.mount_system()
        install(ctx)
        ctx.ssh.sync()
        deployed.record(ctx, self.id, cdhashes(ctx))
