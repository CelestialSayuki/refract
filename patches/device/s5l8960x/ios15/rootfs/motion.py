"""15.8.8 的 locationd、CoreLocation、CoreMotion 改哪里，做法和原因见 device/s5l8960x/rootfs/motion.py。"""
import struct

from patches.device.s5l8960x.rootfs import motion

TYPE = bytes.fromhex("e0028052"), bytes.fromhex("e0008052")                         # mov w0, #0x17 → #7
MASK_W0 = bytes.fromhex("8042a072"), bytes.fromhex("8000a072")                    # movk w0, #0x214, lsl #16 → #4
MASK_W8 = bytes.fromhex("8842a072"), bytes.fromhex("8800a072")                    # movk w8, …
UNSUPPORTED, PROVIDER, CAPABILITY = (struct.pack("<i", x) for x in (0x10, 0xb4, 0x2dc))


def _platform(kind, table1, mask, words, table2):
    return ((kind, *TYPE, 0), (table1, UNSUPPORTED, PROVIDER, 4), (mask, *words, 0), (table2, UNSUPPORTED, CAPABILITY, 4))


class Motion(motion.Motion):
    id = "rootfs.motion"
    room = (0x3600, 0x3a00)
    hooks = ((0xca7b80, 0x7101a45f, "motion_state"), (0xca7b94, 0x7101045f, "pedometer_state"),     # cmp w2, #0x69 / #0x41
             (0xc9e4ac, 0x528006c2, "configure"))                                                  # mov w2, #0x36
    platform = {
        "locationd": _platform(0x363744, 0x363944, 0x3640b0, MASK_W0, 0x364260),
        "CoreLocation": _platform(0x187328118, 0x18737cc58, 0x18737d37c, MASK_W8, 0x18737d560),
        "CoreMotion": _platform(0x18cc4b3a8, 0x18cd8286c, 0x18cc52ce4, MASK_W8, 0x18cd82cec),
    }
