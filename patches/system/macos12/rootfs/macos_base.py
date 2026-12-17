"""macOS 12.6 系统卷写入独立 System 卷（去掉 x86/Rosetta 缓存、只有 x86 的 Mach-O 与 Mac 硬件专用的内核/固件）。"""
import os

from core import log
from core.patch import Patch


class MacosBase(Patch):
    id = "rootfs.macos_base"
    layer = "rootfs"
    role = "stream"
    feature = "macos"
    note = "macOS 12.6 系统卷（排除 x86 缓存）"

    def apply(self, ctx, art=None):
        from core.patch import stream_skip
        from patches.system.macos12.impl.rootfs.userland import build, deploy_base, x86_only
        if os.geteuid() != 0:
            log.die("系统属主需要以 sudo 运行 rootfs/install")
        ctx.installation.mount_system()
        session = ctx.ssh
        marker = f"/mnt6/.refract-{ctx.t['version']}-rootfs"
        if session.sh(f"test -f {marker} && echo yes || true").strip() == b"yes":
            return
        log.log(f'写入 macOS {ctx.t["os_version"]} 系统 → s{ctx.t["mounts"]["system_b"]}…')
        build(ctx)                                  # 先出改写层，拿到只有 x86 的 Mach-O 清单
        # 覆盖层（rootfs.macos_userland / ipados 等，Patch.replaces）随后整文件替换的路径这里不写
        deploy_base(ctx, session, ctx.mount_userland(), "/mnt6", x86_only(ctx) | stream_skip(ctx))
        session.ensure()
        session.sh(f"touch {marker}")
