"""把 J72 的 AVCaptureSession.plist 换成 13 认的格式。

12.5.8 给 A7 iPad 用的是旧格式（每个预设写 LiveSourceOptions）。13 的 MediaToolbox 已经没有读它的代码，只认 MultiStream，
两个摄像头都被跳过，相机 App 报 Failed to get device。驱动、ISP 固件和 OV5690 / OV9762 的调校数据 13 里都还在，只缺这份表。
以 Air 2（J81，同为 H6ISP 驱动）的表为底，传感器尺寸和帧率换成 J72 实际支持的（实机用 H6ISPDevice::GetCameraConfig 读出）：
  后置 OV5690  2592x1944@24  2592x1460@30  合并像素 1296x972@30、1296x728@60
  前置 OV9762  1280x960@30   1376x776@30
12 的 J72 不提供 60 / 120 帧，这里也不加。

13 的 Celestial 只剩多路输出管线（12 给 A7 用的 BufferQueue 单路管线已删），给每个流设 MultipleOutputSupportEnabled，失败就丢掉摄像头。
H6ISP 自己能给 A7 报 PrimaryScaler / SecondaryScaler 两路，只是属性表把多路输出那几项限定为非 A7，cache_edits 去掉这个限定。

A7 后置全尺寸时，第二路输出和硬件人脸检测不能同时开：第 1 帧就报 SIF Irq 0x400，和第二路多大、人脸检测何时开都无关。
12 只开一路。13 也有单路模式：格式里写 SecondaryScalerUnavailable，拍照和预览就共用主输出；但它还要求双摄或特定处理级别，
A7 不满足时会去要 IntermediateTap（A7 应该没有），实测管线建不起来。SHARED_OUTPUT 去掉这个附加条件，只看 SecondaryScalerUnavailable。
"""
import copy
import os
import plistlib
import struct

from core.overlay import SourceItem, SourceOverlay
from patches.shared.impl.model import device_model

H6ISP, MULTI_OUTPUT_GATE = "/System/Library/MediaCapture/H6ISP.mediacapture", 0x2266c      # mov w0, #8（属性条件：芯片代 != 3）
CELESTIAL = "/System/Library/PrivateFrameworks/Celestial.framework/Celestial"
SHARED_OUTPUT = (0xc6810, 0x0a0802c8, 0x2a0803e8)      # and w8, w22, w8 → mov w8, w8
RELATIVE = "System/Library/Frameworks/MediaToolbox.framework/{}/AVCaptureSession.plist"


def _stream(sensor, crop, **extra):
    return dict(SensorWidth=sensor[0], SensorHeight=sensor[1], SensorCropWidth=crop[0], SensorCropHeight=crop[1], **extra)


LOW = "Video-4by3-Low-Resolution"
BACK = {
    "Photo": _stream((2592, 1944), (2592, 1936)),
    "Video": _stream((2592, 1460), (2592, 1458)),
    LOW: _stream((1296, 972), (1296, 972), Binned=True),             # 全尺寸模式只有 24 帧，低分辨率录像要 30 帧
}
FRONT = {
    "Photo": _stream((1280, 960), (1280, 960)),
    "Video": _stream((1376, 776), (1376, 776)),
    LOW: "Photo",
}
DROPPED = ("8MP", "Square", "1080p30-Cinemascope", "720p60-Binned", "720p120")


def convert(native, template, single_output=False):
    """native = 12.5.8 的 J72 表，template = 13 的 J81 表（都是解析后的 plist）。single_output：所有格式都只开一路输出。"""
    out = copy.deepcopy(template)
    for ranges in out["AVCaptureDeviceCommonSettings"].values():
        for key in [k for k in ranges if k.endswith("-SIS")]:
            del ranges[key]
    old = {d["position"]: d for d in native["AVCaptureDevices"] if d.get("mediaType") == "vide"}
    new = {d["position"]: d for d in out["AVCaptureDevices"] if d.get("mediaType") == "vide"}
    if set(old) != {1, 2} or set(new) != {1, 2}:
        raise ValueError("AVCaptureSession.plist 里不是一后一前两个摄像头")
    for position, device in new.items():
        for key, value in old[position].items():
            if not key.startswith("AVCaptureSession") and key != "needsPhotoTNR":     # 13 留下的机型都不用拍照 TNR
                device[key] = value
        device["sisSupported"] = False
        streams = device["MultiStream"]
        streams["FigCaptureStreamFormats"] = copy.deepcopy(BACK if position == 1 else FRONT)
        streams["AVCaptureSessionPresets"]["Common"].pop("PrefersSensorHDR", None)
    back = new[1]["MultiStream"]
    formats, presets = back["AVCaptureDeviceFormats"], back["AVCaptureSessionPresets"]
    photo = formats["8MP"]
    del photo["SISSupported"]
    formats["5MP"] = {**photo, "Width": 2592, "Height": 1936, "SecondaryScalerUnavailable": True}
    formats["Common"]["CaptureStillsFromVideoStream"] = True       # A7 没有 StillImage 这一路，拍照都从视频流取（前置的表本来就这样）
    for name in DROPPED:
        del formats[name]
    for name in ("Photo", "Photo2592x1936"):
        presets["AVCaptureSessionPreset" + name].update(DeviceFormat="5MP", MinFrameRate=15, MaxFrameRate=24)
    for device in new.values():
        streams = device["MultiStream"]
        for name, item in streams["AVCaptureDeviceFormats"].items():
            if single_output and name != "Common":
                item["SecondaryScalerUnavailable"] = True
            if name != "Common" and item["CaptureStreamFormat"] not in streams["FigCaptureStreamFormats"]:
                raise ValueError(f"格式 {name} 指向不存在的 {item['CaptureStreamFormat']}")
        for name, item in streams["AVCaptureSessionPresets"].items():
            if isinstance(item, dict) and item.get("DeviceFormat", "Common") not in streams["AVCaptureDeviceFormats"]:
                raise ValueError(f"预设 {name} 指向不存在的 {item['DeviceFormat']}")
    return out


def cache_edits(cache, sites=((H6ISP, (MULTI_OUTPUT_GATE, 0x52800100, 0x52800000)), (CELESTIAL, SHARED_OUTPUT))):
    return [(cache.images[image].address + offset, struct.pack("<I", old), struct.pack("<I", new))
            for image, (offset, old, new) in sites]


def build(ctx, template=RELATIVE, single_output=False):
    def load(profile, relative, model):
        with open(f"{ctx.mount_rootfs(profile)}/{relative.format(model)}", "rb") as stream:
            return plistlib.load(stream)
    path = ctx.wk("camera/AVCaptureSession.plist")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as stream:
        plistlib.dump(convert(load(ctx.native, RELATIVE, device_model(ctx)), load("j96", template, "J81"), single_output), stream, fmt=plistlib.FMT_BINARY)
    return path


class CameraConfig(SourceOverlay):
    id = "rootfs.camera_config"
    feature = "core"
    requires = ("rootfs.model_files",)          # 它整目录补 MediaToolbox.framework/J72，这里再替换其中一份
    note = "J72 摄像头配置换成 13 的 MultiStream 格式"

    def items_for(self, ctx):
        return (SourceItem(source="derive:session", dest=RELATIVE.format(device_model(ctx)), op="copy", depends_on_signing=False,
                           mode=0o644, uid=0, gid=0, check={"plist": True}),)

    def derive(self, ctx, name, item):
        return build(ctx)
