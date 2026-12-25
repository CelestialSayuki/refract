"""Home 键（单击显示桌面、双击调度中心、长按启动台）与电源键（短按锁屏睡眠、长按关机对话框），见 impl/rootfs/homed.py。"""
from core.patch import Patch


class HardwareButtons(Patch):
    id = "rootfs.hardware_buttons"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    settings = {"hardware_buttons": True}             # 同 impl/rootfs/homed.py SETTING 与 enabled()
    note = "refract-homed：旁听 AppleM68Buttons 的 Home（0x0C/0x40）与电源键（0x0C/0x30），不拦截事件"

    @property
    def checkpoint_version(self):
        """断点按源码（homed.m）与 impl 的摘要（impl source_digest）：代码改了，装好的系统上 patch-rootfs 也会重装这一层。
        层里只有系统卷上不经 firmlink 的路径，apply 部署前再按设备上的 firmlink 清单核对一次（data_volume.check_layer）。"""
        from patches.device.t7001.macos12.impl.rootfs.homed import source_digest
        return source_digest()[:16]

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.homed import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.homed import DAEMON, PLIST, build, enabled
        from patches.system.macos12.impl.rootfs.data_volume import check_layer
        root, _ = build(ctx)
        install = enabled(ctx)
        ctx.patch_reports[self.id] = dict(installed=install)
        ctx.installation.mount_system()
        check_layer(ctx, root, self.id)
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        if not install:     # 之前装过、这次关掉：删掉旧的代理
            ctx.ssh.sh(f"/bin/rm -f /mnt6/{DAEMON} /mnt6/{PLIST}")
        ctx.ssh.sync()
