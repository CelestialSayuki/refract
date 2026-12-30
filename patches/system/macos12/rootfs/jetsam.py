"""jetsam 表（launchd 读的 com.apple.jetsamproperties.<机型>.plist）用 macOS 自带的，不改。

内核在内存不够时的做法和 macOS 一样（kc.macos_memory），这张表也就照原样用。以前的版本抬过档位、放宽过上限，
这里把原表写回去，已经装好的系统跑一次 patch-rootfs 就恢复。
"""
from pathlib import Path

from patches.system.macos12.rootfs import layer

TABLES = "System/Library/LaunchDaemons/com.apple.jetsamproperties.*.plist"


@layer.overlay("macos-jetsam")
def build(ctx, root):
    mac = Path(ctx.mount_userland())
    for table in mac.glob(TABLES):
        out = root / table.relative_to(mac)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(table.read_bytes())


class Jetsam(layer.Layer):
    id = "rootfs.jetsam"
    note = "jetsam 表：macOS 原样（以前的版本改过，写回去）"
    checkpoint_version = "stock-v1"

    build = staticmethod(build)
