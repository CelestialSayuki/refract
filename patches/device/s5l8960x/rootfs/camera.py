"""A7 iPad 的摄像头：把 AVCaptureSession.plist 换成新系统认的格式。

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
A7 不满足时会去要 IntermediateTap（A7 应该没有），实测管线建不起来。第二处改动去掉这个附加条件，只看 SecondaryScalerUnavailable。

14 起由 CMCapture 从自己的框架目录读这份表，Celestial 的管线也搬到了 CMCapture，两处代码的改动相同。
14 起只要开第二路，前置拍照和前后置录像也在第 1 帧报 SIF Irq 0x400（13 只有后置全尺寸会），所以每种格式都只开一路，和 12 一样。

15 的相机能力改查 AVGestalt 的机型表（_devices），里面没有 A7 iPad：相机 App 只剩前置，也不能录像（A8 iPhone 的 15 同样）。
借 J81 那一项：名字换成本机，能力改成本机的（iPad Air 没有连拍和慢动作；取自实机 MobileGestalt）。
"""
import copy
from pathlib import Path
import plistlib
import struct

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model

H6ISP = "/System/Library/MediaCapture/H6ISP.mediacapture"
CELESTIAL = "/System/Library/PrivateFrameworks/Celestial.framework/Celestial"
CMCAPTURE = "/System/Library/PrivateFrameworks/CMCapture.framework/CMCapture"
SITES = {       # (库, 库内偏移, 原指令, 新指令)：属性条件“芯片代 != 3”；共用主输出的附加条件
    "ios13": ((H6ISP, 0x2266c, 0x52800100, 0x52800000), (CELESTIAL, 0xc6810, 0x0a0802c8, 0x2a0803e8)),     # mov w0, #8；and w8, w22, w8 → mov w8, w8
    "ios14": ((H6ISP, 0x22684, 0x52800100, 0x52800000), (CMCAPTURE, 0x1248fc, 0x0a090289, 0xd503201f)),    # and w9, w20, w9
    "ios15": ((H6ISP, 0x1fbdc, 0x52800100, 0x52800000), (CMCAPTURE, 0x8c240, 0x0a1b02c8, 0x2a1b03e8)),     # and w8, w22, w27
}
_J81, _MAX = 0x1a387bcb0, (2**63 - 1).to_bytes(8, "little")
AVGESTALT = (
    (_J81 + 0x15, b"\1", b"\0"),                                    # FrontFacingCameraBurstCapability
    (_J81 + 0x1f, b"\1", b"\0"),                                    # MedusaOverlayAppCapability
    (_J81 + 0x26, b"\1", b"\0"),                                    # RearFacingCameraBurstCapability
    (_J81 + 0x2b, b"\1", b"\0"),                                    # RearFacingCameraHFRCapability
    (_J81 + 0xa8, (120).to_bytes(8, "little"), _MAX),               # RearFacingCameraHFRVideoCapture720pMaxFPS
)
FILENAME = "AVCaptureSession.plist"
NATIVE = "System/Library/Frameworks/MediaToolbox.framework/{}"
CMCAPTURE_CONFIG = "System/Library/PrivateFrameworks/CMCapture.framework/{}"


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
    """native = 12.5.8 的本机表，template = 同版本 J81 的表（都是解析后的 plist）。single_output：所有格式都只开一路输出。"""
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


class Camera(SourceOverlay):
    id = "rootfs.camera"
    versions = tuple(SITES)
    requires = ("rootfs.model_files",)          # 它整目录补 MediaToolbox.framework/<机型>，13 在这里再替换其中一份
    note = "本机摄像头配置换成 MultiStream 格式"

    def _directory(self, ctx):
        return NATIVE if ctx.t["version"] == "ios13" else CMCAPTURE_CONFIG

    def items_for(self, ctx):
        model = device_model(ctx)
        directory, plist = self._directory(ctx).format(model), dict(op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0, check={"plist": True})
        setup = () if ctx.t["version"] == "ios13" else (
            SourceItem(source=f"device_s1:{NATIVE.format(model)}/CameraSetup.plist", dest=f"{directory}/CameraSetup.plist", **plist),)
        return (SourceItem(source="derive:session", dest=f"{directory}/{FILENAME}", **plist), *setup)

    def derive(self, ctx, name, item):
        def load(profile, directory, model):
            return plistlib.loads((Path(ctx.mount_rootfs(profile)) / directory.format(model) / FILENAME).read_bytes())
        output = Path(ctx.wk("camera")) / FILENAME
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(plistlib.dumps(convert(load(ctx.native, NATIVE, device_model(ctx)), load("j96", self._directory(ctx), "J81"),
                                                  single_output=ctx.t["version"] != "ios13"), fmt=plistlib.FMT_BINARY))
        return str(output)

    def cache_edits(self, ctx, cache):
        edits = [(cache.images[image].address + offset, struct.pack("<I", old), struct.pack("<I", new))
                 for image, offset, old, new in SITES[ctx.t["version"]]]
        if ctx.t["version"] == "ios15":
            edits += [(0x1a3888b75, b"J81-J82\0", f"{device_model(ctx)}-J82\0".encode()), *AVGESTALT]       # _devices 名字
        return edits
