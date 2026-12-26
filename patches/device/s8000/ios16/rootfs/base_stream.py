"""D21AP 系统与两个 Cryptex 作为同一份用户态安装。"""
from core.patch import Patch
from ..impl.rootfs import cryptexes


class BaseStream(Patch):
    id = "rootfs.base_stream"
    layer = "rootfs"
    role = "stream"
    note = "D21AP 20H392 系统、SystemOS 和 AppOS"

    def apply(self, ctx, art=None):
        ctx.installation.mount_system()
        cryptexes.check_mount(ctx)
        ctx.ssh.deploy_path(str(ctx.install_images["os"]), "/mnt6")
        cryptexes.deploy(ctx)
