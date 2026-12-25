"""亮度下限（防止滑块到 0 时黑屏）与可选的环境光自动亮度（默认关），见 impl/rootfs/autobrightness.py。"""
from core.patch import Patch


class Autobrightness(Patch):
    id = "rootfs.autobrightness"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    settings = {"brightness_floor": True, "auto_brightness": False}   # 同 impl/rootfs/autobrightness.py enabled()
    note = "refract-autobrightnessd：亮度下限约 4 nits（FloorNits 默认值）；auto_brightness 开时按环境光调亮度（CoreBrightness 自动亮度开着则让路）"

    @property
    def checkpoint_version(self):
        """断点按源码（autobrightness.m）与 impl 的摘要（impl source_digest）：代码改了，装好的系统上 patch-rootfs 也会重装这一层。
        层里只有系统卷上不经 firmlink 的路径，apply 部署前再按设备上的 firmlink 清单核对一次（data_volume.check_layer）。"""
        from patches.device.t7001.macos12.impl.rootfs.autobrightness import source_digest
        return source_digest()[:16]

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.autobrightness import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.autobrightness import build, enabled
        from patches.system.macos12.impl.rootfs.data_volume import check_layer
        root, _ = build(ctx)
        install, auto = enabled(ctx)
        ctx.patch_reports[self.id] = dict(floor=install, auto=auto)
        ctx.installation.mount_system()
        check_layer(ctx, root, self.id)
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        if not install:     # 之前装过、这次关掉：删掉旧的代理
            ctx.ssh.sh("/bin/rm -f /mnt6/usr/libexec/refract-autobrightnessd "
                       "/mnt6/System/Library/LaunchAgents/com.refract.autobrightness.plist")
        ctx.ssh.sync()
