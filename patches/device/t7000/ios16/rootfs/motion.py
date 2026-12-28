"""20H392 的 locationd、CoreLocation、CoreMotion 识别 N56 并启用原有 M8 能力。"""
from patches.system.ios16.rootfs import motion


class Motion(motion.Motion):
    id = "rootfs.motion"
