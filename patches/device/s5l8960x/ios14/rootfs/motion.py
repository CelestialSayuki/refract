"""14.8 的 locationd、CoreLocation、CoreMotion 改哪里，做法和原因见 device/s5l8960x/rootfs/motion.py。"""
from patches.device.s5l8960x.rootfs import motion
from patches.device.s5l8960x.rootfs.motion import J72

TYPE = bytes.fromhex("e0028052"), bytes.fromhex("e0008052")                         # mov w0, #0x17 → #7
MASK = bytes.fromhex("ca10a072"), bytes.fromhex("4a00a072")                       # movk w10, #0x86, lsl #16 → #2


def _platform(kind, table1, mask, table2, group):
    """group = 表 2 里枚举 0x3b 的那一组（表 1 里 J96 那组三份都是 0x1c）。"""
    return ((kind, *TYPE, 0), (table1, b"\0", b"\x1c", 1), (mask, *MASK, 0), (table2, b"\0", bytes([group]), 1))


class Motion(motion.Motion):
    id = "rootfs.motion"
    room = (0x3200, 0x35f0)
    hooks = ((0xb8ca4c, 0x71019c5f, "motion_state"), (0xb8ca60, 0x7101045f, "pedometer_state"),
             (0xb833c4, 0x52800622, "configure"))                                                  # mov w2, #0x31
    platform = {
        "locationd": _platform(0x300eec, 0xfdcbbf + J72, 0x301524, 0xfdcc71 + J72, 0xa3),
        "CoreLocation": _platform(0x185f77140, 0x185fa814e + J72, 0x185f77748, 0x185fa8200 + J72, 0xa7),
        "CoreMotion": _platform(0x18ac3146c, 0x18ad43a86 + J72, 0x18ac31a74, 0x18ad43b38 + J72, 0xa7),
    }
