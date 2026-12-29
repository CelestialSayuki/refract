"""20H392 的 locationd、CoreLocation、CoreMotion 认 A7 iPad，补回 M7 的 CLOscar。

传输层和 M8 是同一份 oscar_cl.c，-DM7 换包长。机型的做法同 15（device/s5l8960x/rootfs/motion.py）：三份代码都还认得 J72 的 product-id
（枚举 0x26），只是两张 int32 表里落到“不支持”。表项指到 J81 的分支，再把那两处常数改成 M7 的；这些机型不用这份系统。
协处理器类型位 0x17 → 7，与 15 相同。能力掩码从 15 起整体挪过：把两版各枚举的值都算出来对照，bit 7 以上左移 3 位，0x40601 → 0x203001。
"""
import struct

from patches.device.s5l8960x.rootfs import motion as a7
from patches.system.ios16.rootfs import motion

TYPE = struct.pack("<I", 0x528002E0), struct.pack("<I", 0x528000E0)               # mov w0, #0x17 → #7


def tables(kind, table1, mask, table2, *, reg=19, unsupported=(0x10, 0x10), branch=(0xB4, 0x33C)):
    """两处常数和两张表里 J72 的那一项；reg 是放掩码的寄存器，branch 是 J81 的表项。"""
    old, new = (struct.pack("<I", 0x72A00000 | half << 5 | reg) for half in (0x10A0, 0x20))      # movk w<reg>, …, lsl #16
    (u1, u2), (b1, b2) = (tuple(struct.pack("<i", x) for x in pair) for pair in (unsupported, branch))
    return (kind, *TYPE, 0), (table1, u1, b1, 4), (mask, old, new, 0), (table2, u2, b2, 4)


class Motion(motion.Motion):
    id = "rootfs.motion"
    note = "locationd、CoreLocation、CoreMotion 认本机，补回 M7 的 CLOscar"
    defines = ("M7",)
    platform = {
        "locationd": tables(0x3b6280, 0x3b64c4, 0x3b6cd0, 0x3b6ed8),
        "CoreLocation": tables(0x191d09c78, 0x191d6d74c, 0x191d6df28, 0x191d6e1e0, reg=20),
        "CoreMotion": tables(0x191939868, 0x191b22df8, 0x191941038, 0x191b232cc),
    }
    _platform = a7.Motion._platform

    def locationd(self, ctx, original):
        return motion.patch_locationd(original, (*self._platform(ctx, "locationd"), *motion.OSCAR_EDITS))

    def cache_edits(self, ctx, cache):
        return self._platform(ctx, "CoreLocation", "CoreMotion")
