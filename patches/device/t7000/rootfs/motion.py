"""把 A8 iPhone 放回 CLPlatformInfo 的受支持分组，locationd、CoreLocation、CoreMotion 三份同样的改写，否则守护进程和客户端判断不一致。

CLPlatformInfo::queryEmbeddedSystemHardware 用 product-id 得到硬件枚举（devices/ 的 cl_platform：N56 0x34、N61 0x35，J96 0x3d），
随后两个函数各用一张按枚举取跳转的分组表决定平台能力：表 1 给运动协处理器类型位，表 2 给能力掩码。13.7 里 N56 / N61 受支持；
14 起两张表里都落到 "Old hardware,%d is not supported"。枚举本身不改，locationd 里机型专用的分支不受影响。

两张表怎么改见 ios14、ios15 的 rootfs/motion.py。

共享缓存的地址按 J96 的写；表的地址都是 N56 那一项，别的机型按枚举挪。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import hw
from patches.lib.userland import macho_patch

LOCATIOND = "usr/libexec/locationd"
N56 = 0x34


class Motion(SourceOverlay):
    note = "本机放回 CoreLocation / CoreMotion 的受支持分组"
    # 各系统填 {"locationd"、"CoreLocation"、"CoreMotion": ((位置, 原字节, 新字节, 表项大小；0 = 不随机型挪), …)}；
    # locationd 是文件偏移，其余是共享缓存地址，表的位置是 N56 那一项
    sites = {}
    items = (SourceItem(source="patch:locationd", dest=LOCATIOND, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def _edits(self, ctx, *images):
        index = hw(ctx)["cl_platform"] - N56
        return [(at + index * size, bytes.fromhex(before), bytes.fromhex(after))
                for image in images for at, before, after, size in self.sites[image]]

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("motion")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / LOCATIOND).read_bytes(), self._edits(ctx, name), name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def cache_edits(self, ctx, cache):
        return self._edits(ctx, "CoreLocation", "CoreMotion")
