"""系统镜像写入 System，SystemOS / AppOS 两个 cryptex 展平进 Preboot 目录。

N56 拿不到 Cryptex1 票据，不走挂载：镜像里 /System/Cryptexes/{OS,App} 指向 ../../private/preboot/Cryptexes/*，
N56 容器没有 Preboot 卷，/private/preboot 就是 System16 上的普通目录，内容直接放进去。
dyld 在 cryptex 嫁接失败时退回 /System/Library/Caches/com.apple.dyld/，那里建指向展平 cryptex 的链接。
"""
from core import log, rootread
from core.patch import Patch, stream_skip
from patches.system.ios16.rootfs.common import source, system


class BaseStream(Patch):
    id = "rootfs.base_stream"
    layer = "rootfs"
    role = "stream"
    note = "系统镜像 + 展平 cryptex"

    def apply(self, ctx, art=None):
        rootread.require_owner_access()
        mnt, rd, src = system(ctx), ctx.ssh, source(ctx)
        if rd.sh(f"test -f {mnt}/.refract-{ctx.t['version']}-rootfs && echo yes || true").strip() == b"yes":
            return
        log.log(f'写入 {ctx.t["os_version"]} 系统 → s{ctx.t["mounts"]["system_b"]}…')
        rd.deploy_path(str(src.image("os")), mnt, skip=stream_skip(ctx))
        rd.deploy_path(str(src.image("cryptex_os")), f"{mnt}/private/preboot/Cryptexes/OS",
                       skip=stream_skip(ctx, "private/preboot/Cryptexes/OS"))
        rd.deploy_path(str(src.image("cryptex_app")), f"{mnt}/private/preboot/Cryptexes/App",
                       skip=stream_skip(ctx, "private/preboot/Cryptexes/App"))
        rd.sh(f"ln -sfn ../../../private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld "
              f"{mnt}/System/Library/Caches/com.apple.dyld && touch {mnt}/.refract-{ctx.t['version']}-rootfs && sync")
