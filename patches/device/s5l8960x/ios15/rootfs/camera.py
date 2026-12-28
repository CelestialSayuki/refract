"""15.8.8 的相机改哪里，做法和原因见 device/s5l8960x/rootfs/camera.py。

15 的相机能力改查 AVGestalt 的机型表（_devices），里面没有 A7 iPad：相机 App 只剩前置，也不能录像（A8 iPhone 的 15 同样）。
借 J81 那一项：名字换成本机，能力改成本机的（iPad Air 没有连拍和慢动作；取自实机 MobileGestalt）。
"""
from patches.device.s5l8960x.rootfs import camera
from patches.device.s5l8960x.rootfs.camera import CMCAPTURE, H6ISP
from patches.lib.model import device_model

_J81, _MAX = 0x1a387bcb0, (2**63 - 1).to_bytes(8, "little")
AVGESTALT = (
    (_J81 + 0x15, b"\1", b"\0"),                                    # FrontFacingCameraBurstCapability
    (_J81 + 0x1f, b"\1", b"\0"),                                    # MedusaOverlayAppCapability
    (_J81 + 0x26, b"\1", b"\0"),                                    # RearFacingCameraBurstCapability
    (_J81 + 0x2b, b"\1", b"\0"),                                    # RearFacingCameraHFRCapability
    (_J81 + 0xa8, (120).to_bytes(8, "little"), _MAX),               # RearFacingCameraHFRVideoCapture720pMaxFPS
)


class Camera(camera.Camera):
    id = "rootfs.camera"
    sites = ((H6ISP, 0x1fbdc, 0x52800100, 0x52800000), (CMCAPTURE, 0x8c240, 0x0a1b02c8, 0x2a1b03e8))      # and w8, w22, w27

    def cache_edits(self, ctx, cache):
        return [*super().cache_edits(ctx, cache), (0x1a3888b75, b"J81-J82\0", f"{device_model(ctx)}-J82\0".encode()), *AVGESTALT]       # _devices 名字
