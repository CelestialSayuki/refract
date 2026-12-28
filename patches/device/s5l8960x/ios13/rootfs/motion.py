"""13.7 的 locationd、CoreLocation、CoreMotion 改哪里，做法和原因见 device/s5l8960x/rootfs/motion.py。"""
import struct

from patches.device.s5l8960x.rootfs import motion


class Motion(motion.Motion):
    id = "rootfs.motion"
    room = (0x3000, 0x31c0)
    hooks = ((0x9fa3d0, 0x71019c5f, "motion_state"), (0x9fa3e4, 0x7101045f, "pedometer_state"),     # cmp w2, #0x67 / #0x41
             (0x9f1578, 0x528005c2, "configure"))                                                  # mov w2, #0x2e
    edits = ((0x8498ec, struct.pack("<I", 0x52800082), struct.pack("<I", 0x52800042)),)       # 命令 4：mov w2, #4 → #2
