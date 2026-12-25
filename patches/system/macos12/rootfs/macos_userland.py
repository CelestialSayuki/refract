"""arm64e 用户态改写层（DSC + Mach-O）覆盖到 System。"""
from core.patch import Patch


class MacosUserland(Patch):
    id = "rootfs.macos_userland"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_base",)
    note = "PAC/ldapr 等改写成 ARMv8.0，4K 页重签"

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.system.macos12.impl.rootfs.userland import build
        return files_under(build(ctx))

    def apply(self, ctx, art=None):
        from patches.system.macos12.impl.rootfs.userland import build, cdhashes, restore_special_modes, special_modes
        from patches.system.macos12.impl.rootfs import deployed
        out = build(ctx)
        modes = special_modes(ctx.mount_userland(), out)
        ctx.installation.mount_system()
        ctx.ssh.deploy_path(str(out), "/mnt6", uid=0, gid=0)
        restore_special_modes(ctx.ssh, modes)
        ctx.ssh.sync()
        deployed.record(ctx, self.id, cdhashes(out))
