"""搬 iPadOS 的 oscard 与 M8 固件，让加速度计等传感器起来（自动旋转的前置）。"""
from core.patch import Patch


class Oscar(Patch):
    id = "rootfs.oscard"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    note = "iPadOS 15.8.8 的 oscard、Oscar 固件（coremotion-oscar2-ipad5b）与启动项"

    def checkpoint_key(self, ctx):
        """断点按 refract-rotate 源码、impl、签名代码与镜像来源的摘要（impl source_digest）：变了，装好的系统上 patch-rootfs 也会重装这一层。
        层里只有系统卷上不经 firmlink 的路径，apply 部署前再按设备上的 firmlink 清单核对一次（data_volume.check_layer）。"""
        from patches.device.t7001.macos12.impl.rootfs.oscar import source_digest
        return source_digest(ctx)[:16]

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.oscar import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.oscar import DAEMON, build
        from patches.system.macos12.impl.rootfs.data_volume import check_layer
        root, _ = build(ctx)
        ctx.installation.mount_system()
        check_layer(ctx, root, self.id)
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        ctx.ssh.sh(f"/bin/rm -f /mnt6/{DAEMON}.entitlements")            # 早先版本误装的签名用文件
        ctx.ssh.sync()
