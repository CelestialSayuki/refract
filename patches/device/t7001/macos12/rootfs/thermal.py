"""温控（端口配置 ios_thermalmonitord；补丁默认关，ports/j81.py 已开启、未上机验证）：iPadOS 15.8.8 自带 J81 模型的
thermalmonitord 顶替 macOS 版。见 impl/rootfs/thermal.py。"""
from core.patch import Patch

MARKER = "/mnt6/usr/libexec/.refract-ios-thermalmonitord"


class IosThermal(Patch):
    id = "rootfs.ios_thermal"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    after = ("rootfs.macos_userland",)
    settings = {"ios_thermalmonitord": False}        # 同 impl/rootfs/thermal.py SETTING 与 enabled()
    note = "ios_thermalmonitord=True 时搬 iPadOS 的 thermalmonitord（J81 原生温控模型；j81 已开启，未上机验证）；关时恢复 macOS 原版"

    def checkpoint_key(self, ctx):
        """断点按 impl、签名代码与镜像来源的摘要（impl source_digest）：变了，装好的系统上 patch-rootfs 也会重装这一层。
        层里只有系统卷上不经 firmlink 的路径，apply 部署前再按设备上的 firmlink 清单核对一次（data_volume.check_layer）。"""
        from patches.device.t7001.macos12.impl.rootfs.thermal import source_digest
        return source_digest(ctx)[:16]

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.thermal import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from pathlib import Path
        from patches.device.t7001.macos12.impl.rootfs.thermal import DAEMON, PLIST, build
        from patches.system.macos12.impl.rootfs import userland
        from patches.system.macos12.impl.rootfs.data_volume import check_layer
        root, hashes = build(ctx)
        ctx.patch_reports[self.id] = dict(installed=bool(hashes))
        ctx.installation.mount_system()
        session = ctx.ssh
        if hashes:
            check_layer(ctx, root, self.id)
            session.deploy_path(str(root), "/mnt6", uid=0, gid=0)
            session.sh(f"touch {MARKER}; /bin/rm -f /mnt6/{DAEMON}.entitlements")     # 后者：早先版本误装的签名用文件
        elif session.sh(f"test -e {MARKER} && echo yes || true").strip() == b"yes":
            # 之前装过、这次关掉：放回 macOS 版（改写层里的 arm64 版与原版 plist）
            session.deploy_path(str(userland.out_dir(ctx) / DAEMON), f"/mnt6/{DAEMON}", uid=0, gid=0)
            session.deploy_path(str(Path(ctx.mount_userland()) / PLIST), f"/mnt6/{PLIST}", uid=0, gid=0)
            session.sh(f"/bin/rm -f {MARKER}")
        session.sync()
