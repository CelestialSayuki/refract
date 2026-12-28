"""15.8.8 的 CLPlatformInfo 两张分组表。

表是 int32 相对偏移。表 1 指到 J96 / N66 共用的分支。表 2 指到一个 16 字节的桩，直接给出掩码 0x028af40781：15 的 M8 / Oscar 低位与分组位，
加上原机的 iPhone 能力字段按 15 的布局平移（20/21/22/26/30/32 → 21/22/23/27/31/33）；A9 / AOP 才有的新位（14、28、52）不要。
桩借用一段冷门的旧诊断代码，它唯一的条件前驱改成 nop，落回原本的“返回 0”。
"""
from patches.device.t7000.rootfs import motion

STUB = "28f080d2885eb1f24800c0f2daffff17"               # 库里的桩：movz / movk x8 掩码; b 出口


def _sites(table1, table2, branch, stub, target=None):
    target = target or ("e0030000", STUB)
    return ((table1, "10000000", "e4000000", 4), (table2, "10000000", target[0], 4),
            (branch[0], branch[1], "1f2003d5", 0), (stub[0], stub[1], target[1], 0))


class Motion(motion.Motion):
    id = "rootfs.motion"
    sites = {
        "locationd": _sites(0x36397c, 0x364298, (0x363e44, "c0190035"), (0x36417c, "f40300f9a079009000b02291247d00b0"),
                            ("ac030000", "20f080d2805eb1f24000c0f2e7ffff17")),
        "CoreLocation": _sites(0x18737cc90, 0x18737d598, (0x18737d110, "601b0035"), (0x18737d47c, "f40300f9e00100f000001c9144020090")),
        "CoreMotion": _sites(0x18cd828a4, 0x18cd82d24, (0x18cc52a78, "601b0035"), (0x18cc52de4, "f40300f9a013009000400a91c41300f0")),
    }
