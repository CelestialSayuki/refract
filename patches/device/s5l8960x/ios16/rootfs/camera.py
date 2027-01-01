"""16.7.16 的相机改哪里，做法和原因见 device/s5l8960x/rootfs/camera.py 和 ios15/rootfs/camera.py。

AVGestalt 借 iPad 5 那一项：先改成 J81 在 15 的值，再改成本机的。镜头校准表 iPad 5 只带自己的，用本机 12 的（和 15.8.8 的逐字节相同）。
16 起要在 CameraSetup.plist 的公共部分写防抖处理器的版本号，12 的表里没有，不补的话后置录像没有画面（同 s8000/ios16/rootfs/camera.py）。
"""
from pathlib import Path
import plistlib

from core.overlay import SourceItem
from patches.device.s5l8960x.rootfs import camera
from patches.device.s5l8960x.rootfs.camera import CMCAPTURE, H6ISP, NATIVE
from patches.device.s8000.ios16.rootfs.camera import setup
from patches.lib.model import device_model
from patches.system.ios16.rootfs import avgestalt, h6isp

ADC = "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-athena.bin.gz"
NOP = 0xd503201f
FEATURES = (                # 特性表内偏移，iPad 5 的值，本机的值
    (0x02, "01", "00"),     # CameraFrontFlashCapability
    (0x3b, "01", "00"),     # MedusaOverlayAppCapability
    (0x3f, "01", "00"),     # PipelinedStillImageProcessingCapability
    (0x42, "01", "00"),     # RearFacingCameraBurstCapability
    (0x47, "01", "00"),     # RearFacingCameraHFRCapability
    (0x50, "01", "00"),     # SupportsIrisCapture
    (0xe0, "7800000000000000", "ffffffffffffff7f"),     # RearFacingCameraHFRVideoCapture720pMaxFPS
)


class Camera(camera.Camera):
    id = "rootfs.camera"
    sites = ((H6ISP, 0x20130, 0x52800100, 0x52800000), (CMCAPTURE, 0x797c4, 0x0a0802e8, NOP))      # and w8, w23, w8
    donor, features = avgestalt.NAME, FEATURES

    def items_for(self, ctx):
        session, table = super().items_for(ctx)
        table.source = "derive:setup"
        return (session, table, SourceItem(source=f"ipsw:native:{ADC}", dest=ADC, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0))

    def derive(self, ctx, name, item):
        if name != "setup":
            return super().derive(ctx, name, item)
        table = plistlib.loads((Path(ctx.mount_rootfs(ctx.native)) / NATIVE.format(device_model(ctx)) / "CameraSetup.plist").read_bytes())
        setup(table)
        output = Path(ctx.wk("camera")) / "CameraSetup.plist"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
        return str(output)

    def cache_edits(self, ctx, cache):
        model = device_model(ctx)
        return [*super().cache_edits(ctx, cache), *self.plugin_edits(cache), *avgestalt.cache_edits(cache, model, self.donor, {model: self.features})]

    def plugin_edits(self, cache):
        return h6isp.cache_edits(cache)
