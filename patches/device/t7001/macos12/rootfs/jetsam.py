"""macOS 自带的 jetsam 表按 2 GB + iOS 内核调档：显示、输入、登录与关键守护进程排在 App 之后被杀。"""
from core.patch import Patch


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    note = ("jetsam 表：WindowServer/hidd/触摸/屏幕键盘/watchdogd 19，登录与关键守护进程 18，音频蓝牙 Wi-Fi 12，Dock 等 11；"
            "显示、输入、登录、看门狗另给 1536 MB 非致命软上限（max_task_pmem 的 1024 MB 系统级上限是致命的）；"
            "系统设置面板等界面服务的软上限 15 → 300 MB、档位与 App 相同")

    @property
    def checkpoint_version(self):
        """断点按 impl/rootfs/jetsam.py 的摘要：改了表，装好的系统上 patch-rootfs 也会重写（只写系统卷上这一份 plist）。
        摘要里还有 build_inputs.digest 共用的签名代码和工具链版本，它们变了只是把同样的表多写一次。"""
        from patches.device.t7001.macos12.impl.rootfs.jetsam import source_digest
        return source_digest()[:16]

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.jetsam import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.jetsam import build
        from patches.system.macos12.impl.rootfs.data_volume import check_layer
        root, changes, limits = build(ctx)
        ctx.patch_reports[self.id] = dict(raised=[f"{c}/{label}: {old}→{new}" for c, label, old, new in changes],
                                          limits=[f"{c}/{label}: {old}→{new}" for c, label, old, new in limits])
        ctx.installation.mount_system()
        check_layer(ctx, root, self.id)
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        ctx.ssh.sync()
