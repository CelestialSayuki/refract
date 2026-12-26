"""N56 的 AVCaptureSession.plist 转成 14.8 CMCapture 读取的形式。

N66 的同名文件从 13.7 到 14.8 只有设备一级的键变了：focusModes、exposureModes、flashModes
等能力列表全部删掉，后置镜头多出 hasAutoFocus；MultiStream 里的格式表、流格式和预设不变。
N56 的 12.5.8 原厂文件已经带 MultiStream，这里只补 hasAutoFocus。
"""
from pathlib import Path
import plistlib

from core.overlay import SourceItem, SourceOverlay


SOURCE = "System/Library/Frameworks/MediaToolbox.framework/N56"
DEST = "System/Library/PrivateFrameworks/CMCapture.framework/N56"
# AVCaptureFocusModeAutoFocus / AVCaptureFocusModeContinuousAutoFocus
AUTO_FOCUS_MODES = (1, 2)


def convert(raw):
    config = plistlib.loads(raw)
    cameras = [device for device in config["AVCaptureDevices"]
               if device.get("mediaType") == "vide"]
    if not cameras:
        raise ValueError("AVCaptureSession.plist 里没有视频设备")
    for device in cameras:
        if "MultiStream" not in device:
            raise ValueError(f"{device.get('uniqueID')} 没有 MultiStream 格式表")
        if any(mode in AUTO_FOCUS_MODES for mode in device.get("focusModes", ())):
            device["hasAutoFocus"] = True
    return plistlib.dumps(config, fmt=plistlib.FMT_BINARY)


class CameraConfig(SourceOverlay):
    """N56 相机配置放到 14.8 读取的位置。

    13.7 从 MediaToolbox.framework/<机型>/ 读 AVCaptureSession.plist 与 CameraSetup.plist，
    rootfs.model_files 把 N56 的原厂文件补在那里。14.8 改由 CMCapture 按 MobileGestalt 的
    DeviceName 读 CMCapture.framework/<机型>/，目录不存在就用 Default；Default 只有旧式预设、
    没有 MultiStream 格式表，相机 App 报 unsupported session preset、加不上输入。
    """
    id = "rootfs.camera_config"
    feature = "core"
    note = "N56 相机配置（AVCaptureSession / CameraSetup）放进 CMCapture.framework/N56"
    items = (
        SourceItem(source="device_s1:" + SOURCE + "/CameraSetup.plist",
                   dest=DEST + "/CameraSetup.plist", op="copy",
                   depends_on_signing=False, mode=0o644, uid=0, gid=0,
                   check={"plist": True}),
        SourceItem(source="derive:session", dest=DEST + "/AVCaptureSession.plist",
                   op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0,
                   check={"plist": True}),
    )

    def derive(self, ctx, name, item):
        relative = SOURCE + "/AVCaptureSession.plist"
        if ctx.donor_dir:
            raw = (Path(ctx.donor_dir) / relative).read_bytes()
        else:
            session = ctx.ssh
            ctx.verify_device_system(session)
            session.mount(ctx.t["mounts"]["native"], "/mnt1", ro=True)
            raw = session.sh(f'cat "/mnt1/{relative}"')
        output = Path(ctx.wk("camera-config")) / "AVCaptureSession.plist"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(convert(raw))
        return str(output)
