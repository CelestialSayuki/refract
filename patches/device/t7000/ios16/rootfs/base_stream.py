"""D21 16.7.16 系统镜像写入 System16，SystemOS / AppOS 两个 cryptex 展平进 Preboot 目录。

N56 拿不到 Cryptex1 票据，不走挂载：镜像里 /System/Cryptexes/{OS,App} 指向 ../../private/preboot/Cryptexes/*，
N56 容器没有 Preboot 卷，/private/preboot 就是 System16 上的普通目录，内容直接放进去。
dyld 在 cryptex 嫁接失败时退回 /System/Library/Caches/com.apple.dyld/，那里建指向展平 cryptex 的链接。
"""
import os

from core import log
from core.patch import Patch, stream_skip
from patches.device.t7000.ios16.impl.rootfs.common import image
from patches.device.t7000.ios16.rootfs._common import system


class BaseStream(Patch):
    id = "rootfs.base_stream"
    layer = "rootfs"
    role = "stream"
    note = "D21 16.7.16 系统镜像 + 展平 cryptex"

    def apply(self, ctx, art=None):
        # 不需要 sudo：设备端写入走 SSH（本来就是 root），本地只需只读挂载镜像。
        # 属主模式由 image() 里的 owners_on() 实测把关（挂载卷无 noowners 即通过），
        # 早期"必须 euid==0"的硬检查是 apfs-fuse 时代的遗留，在 macOS 上过于保守。
        mnt, rd = system(ctx), ctx.ssh
        if rd.sh(f"test -f {mnt}/.refract-ios16-rootfs && echo yes || true").strip() == b"yes":
            return
        log.log(f'写入 16.7.16 系统 → s{ctx.t["mounts"]["system_b"]}…')
        rd.deploy_path(str(image("os")), mnt, skip=stream_skip(ctx))
        rd.deploy_path(str(image("cryptex_os")), f"{mnt}/private/preboot/Cryptexes/OS",
                       skip=stream_skip(ctx, "private/preboot/Cryptexes/OS"))
        rd.deploy_path(str(image("cryptex_app")), f"{mnt}/private/preboot/Cryptexes/App",
                       skip=stream_skip(ctx, "private/preboot/Cryptexes/App"))
        rd.sh(f"ln -sfn ../../../private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld "
              f"{mnt}/System/Library/Caches/com.apple.dyld && touch {mnt}/.refract-ios16-rootfs && sync")
