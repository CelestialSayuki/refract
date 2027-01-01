"""17.7.12 的相机改哪里，做法同 ios16/rootfs/camera.py。iPad 6 的缓存没有 H6ISP 插件，从 15.8.8 派生（见 t7001/ios17/rootfs/camera.py），改成认 A7。"""
from pathlib import Path

from core.overlay import SourceItem
from patches.device.s5l8960x.ios15.rootfs import camera as ios15
from patches.device.s5l8960x.ios16.rootfs import camera as ios16
from patches.device.s5l8960x.rootfs.camera import CMCAPTURE, H6ISP
from patches.lib.userland import macho_patch
from patches.system.ios16.rootfs import camera as plugin
from patches.system.ios16.rootfs.common import source
from patches.system.ios17.rootfs import avgestalt, capture_session

FEATURES = (                # 特性表内偏移，iPad 6 的值，本机的值
    (0x02, "01", "00"),     # CameraFrontFlashCapability
    (0x35, "01", "00"),     # FrontFacingCameraBurstCapability
    (0x3d, "01", "00"),     # HEVCEncodingCapability
    (0x3f, "01", "00"),     # MedusaOverlayAppCapability
    (0x43, "01", "00"),     # PipelinedStillImageProcessingCapability
    (0x47, "01", "00"),     # RearFacingCameraBurstCapability
    (0x4c, "01", "00"),     # RearFacingCameraHFRCapability
    (0x55, "01", "00"),     # SupportsIrisCapture
    (0x100, "7800000000000000", "ffffffffffffff7f"),    # RearFacingCameraHFRVideoCapture720pMaxFPS
)


class Camera(ios16.Camera):
    id = "rootfs.camera"
    sites = ((CMCAPTURE, 0xf85d8, 0x0a0802a8, ios16.NOP),)      # and w8, w21, w8
    donor, features = avgestalt.NAME, FEATURES

    def items_for(self, ctx):
        return (*super().items_for(ctx), SourceItem(source="patch:plugin", dest=H6ISP.lstrip("/"), op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0))

    def derive(self, ctx, name, item):
        path = super().derive(ctx, name, item)
        return capture_session.convert(path) if name == "session" else path

    def plugin_edits(self, cache):
        return []

    def patch(self, ctx, name, item):
        src = source(ctx)
        plugin.build_plugin(src, Path(ctx.mount_rootfs("j96")), plugin.LIBRARIES[:1])
        binary = plugin._local(src, H6ISP)
        (_, offset, before, after), _ = ios15.Camera.sites
        binary.write_bytes(macho_patch.edit(binary.read_bytes(), ((offset, before, after),), name))
        plugin._sign(binary)
        return str(binary)
