"""把 A8 iPhone 放回 CLPlatformInfo 的受支持分组，locationd、CoreLocation、CoreMotion 三份同样的改写，否则守护进程和客户端判断不一致。

CLPlatformInfo::queryEmbeddedSystemHardware 用 product-id 得到硬件枚举（devices/ 的 cl_platform：N56 0x34、N61 0x35，J96 0x3d），
随后两个函数各用一张按枚举取跳转的分组表决定平台能力：表 1 给运动协处理器类型位，表 2 给能力掩码。13.7 里 N56 / N61 受支持；
14 起两张表里都落到 "Old hardware,%d is not supported"。枚举本身不改，locationd 里机型专用的分支不受影响。

14  表是每项 1 字节。表 1 指到 N66m 那格，得到与 13.7 相同的 0x1f。表 2 没有哪一组给得出 13.7 的掩码 0xa2be0781（低位同 J96：A8 + M8 / Oscar，
    高位同 N66 的 iPhone 能力位；N66m 那组多了 A9 的 AOP / SPU 位，locationd 就去等 AOP 传感器，Oscar 注册的没人用），
    所以指到直接返回初值的那个分支，再把初值从 0xa6be27fe 改成 0xa2be0781。
15  表是 int32 相对偏移。表 1 指到 J96 / N66 共用的分支。表 2 指到一个 16 字节的桩，直接给出掩码 0x028af40781：15 的 M8 / Oscar 低位与分组位，
    加上原机的 iPhone 能力字段按 15 的布局平移（20/21/22/26/30/32 → 21/22/23/27/31/33）；A9 / AOP 才有的新位（14、28、52）不要。
    桩借用一段冷门的旧诊断代码，它唯一的条件前驱改成 nop，落回原本的“返回 0”。

共享缓存的地址按 J96 的写；表的地址都是 N56 那一项，别的机型按枚举挪。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import hw
from patches.lib.userland import macho_patch

LOCATIOND = "usr/libexec/locationd"
N56 = 0x34
STUB = "28f080d2885eb1f24800c0f2daffff17"               # 库里的桩：movz / movk x8 掩码; b 出口


def _ios14(table1, table2, mask):
    return ((table1, "00", "1e", 1), (table2, "00", "95", 1),
            (mask, "caff8452cad7b472", "2af08052ca57b472", 0))      # mov w10, #0x27fe / movk #0xa6be → 0xa2be0781


def _ios15(table1, table2, branch, stub, target=None):
    target = target or ("e0030000", STUB)
    return ((table1, "10000000", "e4000000", 4), (table2, "10000000", target[0], 4),
            (branch[0], branch[1], "1f2003d5", 0), (stub[0], stub[1], target[1], 0))


# (位置, 原字节, 新字节, 表项大小；0 = 不随机型挪)。locationd 是文件偏移，其余是共享缓存地址
SITES = {
    "ios14": {
        "locationd": _ios14(0xfdcbf3, 0xfdcca5, 0x301274),
        "CoreLocation": _ios14(0x185fa8182, 0x185fa8234, 0x185f77488),
        "CoreMotion": _ios14(0x18ad43aba, 0x18ad43b6c, 0x18ac317b4),
    },
    "ios15": {
        "locationd": _ios15(0x36397c, 0x364298, (0x363e44, "c0190035"), (0x36417c, "f40300f9a079009000b02291247d00b0"),
                            ("ac030000", "20f080d2805eb1f24000c0f2e7ffff17")),
        "CoreLocation": _ios15(0x18737cc90, 0x18737d598, (0x18737d110, "601b0035"), (0x18737d47c, "f40300f9e00100f000001c9144020090")),
        "CoreMotion": _ios15(0x18cd828a4, 0x18cd82d24, (0x18cc52a78, "601b0035"), (0x18cc52de4, "f40300f9a013009000400a91c41300f0")),
    },
}


def edits(ctx, *images):
    index = hw(ctx)["cl_platform"] - N56
    return [(at + index * size, bytes.fromhex(before), bytes.fromhex(after))
            for image in images for at, before, after, size in SITES[ctx.t["version"]][image]]


class Motion(SourceOverlay):
    id = "rootfs.motion"
    versions = tuple(SITES)
    note = "本机放回 CoreLocation / CoreMotion 的受支持分组"
    items = (SourceItem(source="patch:locationd", dest=LOCATIOND, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("motion")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / LOCATIOND).read_bytes(), edits(ctx, name), name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def cache_edits(self, ctx, cache):
        return edits(ctx, "CoreLocation", "CoreMotion")
