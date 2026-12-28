"""J72 摄像头：做法与 14 相同（ios14/rootfs/camera_config.py），两处代码的位置和指令不同，另外要补机型能力。

15 的相机能力改查 AVGestalt 的机型表（_devices），里面没有 J72：相机 App 只剩前置，也不能录像（N56 的 15 同样）。
借 J81 那一项：名字换成 J72，能力改成 J72 的（iPad Air 没有连拍和慢动作；取自实机 MobileGestalt）。
"""
from patches.device.s5l8960x.ios13.rootfs import camera_config
from patches.device.s5l8960x.ios14.rootfs import camera_config as ios14

SITES = ((camera_config.H6ISP, (0x1fbdc, 0x52800100, 0x52800000)),                             # mov w0, #8
         ("/System/Library/PrivateFrameworks/CMCapture.framework/CMCapture", (0x8c240, 0x0a1b02c8, 0x2a1b03e8)))  # and w8, w22, w27
_J81, _MAX = 0x1a387bcb0, (2**63 - 1).to_bytes(8, "little")
AVGESTALT = (
    (_J81 + 0x15, b"\1", b"\0"),                                    # FrontFacingCameraBurstCapability
    (_J81 + 0x1f, b"\1", b"\0"),                                    # MedusaOverlayAppCapability
    (_J81 + 0x26, b"\1", b"\0"),                                    # RearFacingCameraBurstCapability
    (_J81 + 0x2b, b"\1", b"\0"),                                    # RearFacingCameraHFRCapability
    (_J81 + 0xa8, (120).to_bytes(8, "little"), _MAX),               # RearFacingCameraHFRVideoCapture720pMaxFPS
)


def cache_edits(cache, model):
    name = 0x1a3888b75, b"J81-J82\0", f"{model}-J82\0".encode()           # _devices 名字
    return [*camera_config.cache_edits(cache, SITES), name, *AVGESTALT]


class CameraConfig(ios14.CameraConfig):
    id = "rootfs.camera_config"
