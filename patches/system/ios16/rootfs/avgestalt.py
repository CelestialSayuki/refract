"""AVGestalt 的机型表（共享缓存 AVFCapture 的 _devices）里没有本机：借 iPad 5（J71s）那一项，名字换成本机，能力改成本机实际有的。

AVGestaltGetDeviceFeatures 用 HardwareModel 在 _devices（{名字, 特性表}）里按 "-" 拆名字查找；查不到时所有 AVGQ* 问题都没有答案，
相机 App 只剩前置、没有录像。15 上借的是 N66（patches/device/t7000/rootfs/camera.py），16 没有 N66 了，改用同代（A9）的 J71s。
特性表里 15 也有的键取本机在 15 上的值，16 新增的键保留 J71s 的（Bravo / Cinematic / ProRes 等都是 0）。位置在给定的缓存里现找。
"""
import numpy as np

from patches.system.ios16.rootfs.gpu_compat import POINTER, strings

IMAGE = "/System/Library/PrivateFrameworks/AVFCapture.framework/AVFCapture"
NAME = b"J71s-J72s-J71t-J72t\0"
IPHONE = (          # 特性表内偏移，J71s 的值，A8 iPhone 的值
    (0x001, "00", "01"),                                # CameraFlashCapability
    (0x002, "01", "00"),                                # CameraFrontFlashCapability
    (0x004, "00", "01"),                                # CameraLiveEffectsCapability
    (0x031, "00", "01"),                                # FrontFacingCameraBurstCapability
    (0x03b, "01", "00"),                                # MedusaOverlayAppCapability
    (0x03f, "01", "00"),                                # PipelinedStillImageProcessingCapability
    (0x040, "00", "01"),                                # RearFacingCamera60fpsVideoCaptureCapability
    (0x041, "00", "01"),                                # RearFacingCameraAutoHDRCapability
    (0x050, "01", "00"),                                # SupportsIrisCapture
    (0x052, "00", "01"),                                # VideoStillsCapability
    (0x0b8, "6400000000000000", "fa00000000000000"),    # FrontFacingCameraStillDurationForBurst
    (0x0e0, "7800000000000000", "f000000000000000"),    # RearFacingCameraHFRVideoCapture720pMaxFPS
    (0x0f8, "1e00000000000000", "3c00000000000000"),    # RearFacingCameraVideoCapture1080pMaxFPS
    (0x108, "1e00000000000000", "3c00000000000000"),    # RearFacingCameraVideoCapture720pMaxFPS
    (0x120, "1f00000000000000", "1d00000000000000"),    # RearFacingWideCameraFocalLengthIn35mm
)
AIR2 = (            # 特性表内偏移，J71s 的值，J81 在 15.8.8 的值
    (0x002, "01", "00"),                                # CameraFrontFlashCapability
    (0x031, "00", "01"),                                # FrontFacingCameraBurstCapability
    (0x03f, "01", "00"),                                # PipelinedStillImageProcessingCapability
    (0x050, "01", "00"),                                # SupportsIrisCapture
)
FEATURES = {"N56": IPHONE, "N61": IPHONE, "J81": AIR2}


def cache_edits(index, model, donor=NAME, features=FEATURES):
    """donor：借哪一项（整个名字，第一段换成本机）。"""
    name, = [at for at in strings(index, donor) if index.section_at(at) and index.section_at(at)[0].path == IMAGE]
    section = index.images[IMAGE].sections[("__DATA_CONST", "__const")]
    table = np.frombuffer(index.read(section["vm"], section["size"] & ~7), dtype="<u8") & np.uint64(POINTER)
    row, = np.flatnonzero(table == name)
    address = int(table[row + 1])
    renamed = donor.replace(donor.split(b"-")[0], model.encode()).ljust(len(donor), b"\0")
    return [(name, donor, renamed)] + [(address + at, bytes.fromhex(old), bytes.fromhex(new)) for at, old, new in features[model]]
