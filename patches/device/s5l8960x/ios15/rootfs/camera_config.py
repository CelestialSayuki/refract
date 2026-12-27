"""J72 摄像头配置放到 15.8.8 读取的 CMCapture 目录（实现见 impl/rootfs/camera.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.shared.impl.model import device_model
from patches.device.s5l8960x.ios15.impl.rootfs.camera import DIRECTORY, RELATIVE, build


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
