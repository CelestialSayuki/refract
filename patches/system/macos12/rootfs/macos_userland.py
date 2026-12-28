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
        from patches.system.macos12.rootfs.userland import build
        return files_under(build(ctx))

    def apply(self, ctx, art=None):
        from patches.system.macos12.rootfs.data_volume import BOOT_UTIL, BOOT_UTIL_ORIG
        from patches.system.macos12.rootfs.userland import build, restore_special_modes, special_modes
        out = build(ctx)
        modes = special_modes(ctx.mount_userland(), out)
        ctx.installation.mount_system()
        orig = f"/mnt6/{BOOT_UTIL_ORIG}"
        wrapped = ctx.ssh.sh(f'test -e "{orig}" && echo yes || true').strip() == b"yes"
        # rootfs.macos_data 已把它改名、原位换成加载 systembag 的包装：盖掉包装 Data 就解不开锁，要更新的是改了名的那份
        ctx.ssh.deploy_layer(out, skip={BOOT_UTIL} if wrapped else ())
        if wrapped and ctx.ssh.sh(f'cat "{orig}"') != (out / BOOT_UTIL).read_bytes():
            ctx.ssh.deploy_path(str(out / BOOT_UTIL), orig)
        restore_special_modes(ctx.ssh, modes)
        ctx.ssh.sync()
