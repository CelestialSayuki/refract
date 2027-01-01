"""AVGestalt 的机型表里没有 J81：借 iPad 5 那一项（17 里叫 "J71b-J72b"，和 15.8.8 的 J81 项整段只差四个字节），做法同 system/ios16/rootfs/avgestalt.py。

模拟执行 _AVGestaltGetDeviceFeatures：J81 在 15 有的键 17 都在，只有这四个值不同；17 新增的键保留 iPad 5 的。
"""
from patches.system.ios16.rootfs import avgestalt as ios16

NAME = b"J71b-J72b\0"
FEATURES = {"J81": (        # 特性表内偏移，iPad 5 的值，J81 在 15.8.8 的值
    (0x02, "01", "00"),     # CameraFrontFlashCapability
    (0x3d, "01", "00"),     # HEVCEncodingCapability
    (0x43, "01", "00"),     # PipelinedStillImageProcessingCapability
    (0x55, "01", "00"),     # SupportsIrisCapture
)}


def cache_edits(index, model):
    return ios16.cache_edits(index, model, NAME, FEATURES)
