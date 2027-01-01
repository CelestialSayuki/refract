"""21H472 的地址，做法见 device/s5l8960x/ios16/rootfs/motion.py。17 的硬件枚举整体减了 0x1e，J72 是 8；J81 的能力值没变。"""
from functools import partial

from patches.device.s5l8960x.ios16.rootfs import motion
from patches.system.ios16.rootfs.motion import patch_locationd
from patches.system.ios17.rootfs.motion import BSS_HEADER, FACTORY_SLOT, edits

tables = partial(motion.tables, unsupported=(0x44, 0x10), branch=(0x10, 0x3B0))


class Motion(motion.Motion):
    id = "rootfs.motion"
    platform = {
        "locationd": tables(0x1fe65c, 0x7ac094, 0x7aca28, 0x7acc2c),
        "CoreLocation": tables(0x19430c34c, 0x19438e0bc, 0x1942fb290, 0x19438e624, reg=20),
        "CoreMotion": tables(0x193e7f67c, 0x1940cc508, 0x193e6a4dc, 0x1940cca70),
    }

    def locationd(self, ctx, original):
        return patch_locationd(original, (*self._platform(ctx, "locationd"), *edits()), BSS_HEADER, FACTORY_SLOT)
