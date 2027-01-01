"""M8：locationd 补回 CLOscar，做法见 system/ios16/rootfs/motion.py。

J81 在 16、17 的机型表里都还在：locationd、CoreMotion、CoreLocation 都认得它，locationd 的能力值 0x10a03001，
两个框架不改，只要与机型无关的那几处改动。
"""
from patches.system.ios16.rootfs import motion


class Motion(motion.Motion):
    id = "rootfs.motion"
    note = "locationd 补回 M8 的 CLOscar"

    def locationd(self, ctx, original):
        return motion.patch_locationd(original, motion.OSCAR_EDITS)

    def cache_edits(self, ctx, cache):
        return ()
