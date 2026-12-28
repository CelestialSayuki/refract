"""J72 摄像头：配置表与 13 的转换相同（ios13/rootfs/camera_config.py），14 改由 CMCapture 从自己的框架目录读，以 14.8 的 J81 表为底。

两处代码的改动也与 13 相同，Celestial 的管线搬到了 CMCapture：
  H6ISP    多路输出那几个属性去掉“非 A7”的条件（模拟属性表的初始化代码，核对过是 MultipleOutputSupportEnabled 起的几项）
  CMCapture 只看 SecondaryScalerUnavailable 就共用主输出

14 上只要开第二路，前置拍照和前后置录像也在第 1 帧报 SIF Irq 0x400（13 只有后置全尺寸会），所以每种格式都只开一路，和 12 一样。
"""
from core.overlay import SourceItem, SourceOverlay
from patches.shared.model import device_model
from patches.device.s5l8960x.ios13.rootfs import camera_config

DIRECTORY = "System/Library/PrivateFrameworks/CMCapture.framework/{}"
RELATIVE = DIRECTORY + "/AVCaptureSession.plist"
SITES = ((camera_config.H6ISP, (0x22684, 0x52800100, 0x52800000)),                             # mov w0, #8
         ("/System/Library/PrivateFrameworks/CMCapture.framework/CMCapture", (0x1248fc, 0x0a090289, 0xd503201f)))  # and w9, w20, w9


def cache_edits(cache):
    return camera_config.cache_edits(cache, SITES)


def build(ctx):
    return camera_config.build(ctx, RELATIVE, single_output=True)


class CameraConfig(SourceOverlay):
    id = "rootfs.camera_config"
    feature = "core"
    note = "J72 摄像头配置换成 MultiStream 格式，放进 CMCapture"

    def items_for(self, ctx):
        model = device_model(ctx)
        return (SourceItem(source="derive:session", dest=RELATIVE.format(model), op="copy", depends_on_signing=False,
                           mode=0o644, uid=0, gid=0, check={"plist": True}),
                SourceItem(source=f"device_s1:System/Library/Frameworks/MediaToolbox.framework/{model}/CameraSetup.plist",
                           dest=DIRECTORY.format(model) + "/CameraSetup.plist", op="copy", depends_on_signing=False,
                           mode=0o644, uid=0, gid=0, check={"plist": True}))

    def derive(self, ctx, name, item):
        return build(ctx)
