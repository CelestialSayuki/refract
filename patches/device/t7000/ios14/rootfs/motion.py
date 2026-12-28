"""14.8 的 CLPlatformInfo 两张分组表。

表是每项 1 字节。表 1 指到 N66m 那格，得到与 13.7 相同的 0x1f。表 2 没有哪一组给得出 13.7 的掩码 0xa2be0781（低位同 J96：A8 + M8 / Oscar，
高位同 N66 的 iPhone 能力位；N66m 那组多了 A9 的 AOP / SPU 位，locationd 就去等 AOP 传感器，Oscar 注册的没人用），
所以指到直接返回初值的那个分支，再把初值从 0xa6be27fe 改成 0xa2be0781。
"""
from patches.device.t7000.rootfs import motion


def _sites(table1, table2, mask):
    return ((table1, "00", "1e", 1), (table2, "00", "95", 1),
            (mask, "caff8452cad7b472", "2af08052ca57b472", 0))      # mov w10, #0x27fe / movk #0xa6be → 0xa2be0781


class Motion(motion.Motion):
    id = "rootfs.motion"
    sites = {
        "locationd": _sites(0xfdcbf3, 0xfdcca5, 0x301274),
        "CoreLocation": _sites(0x185fa8182, 0x185fa8234, 0x185f77488),
        "CoreMotion": _sites(0x18ad43aba, 0x18ad43b6c, 0x18ac317b4),
    }
