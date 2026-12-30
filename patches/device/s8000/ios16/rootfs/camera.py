"""N66 的相机：A9 的 ISP 插件、拍照处理器和 H.264 编码器从同版本 iPad 5 的共享缓存派生（iPhone 8 Plus 的系统镜像只有 A11 的），
能力表和镜头校准表取自原机 15.8.8。

16 的能力表比 15 多两处，照 iPad 5 的补上，否则相机打不开、录不了像：
- 后摄的 stillImageNoiseReductionAndFusionScheme：不写就走旧的降噪路径，要的噪声参数原机的表里没有。
- 公共的防抖版本号：15 只写在各传感器下面。
"""
from pathlib import Path
import plistlib

from core.patch import Patch
from patches.lib.model import device_model
from patches.lib.userland import macho_patch
from patches.lib.userland.camera import DEST, FILENAMES
from patches.system.ios16.rootfs import avgestalt, derive
from patches.system.ios16.rootfs.common import native, put, record, recorded, source, system

ADC = "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-poseidon.bin.gz"
DATA = {("__DATA", "__data")}                                          # ISP 固件、Metal 着色器
LIBRARIES = {
    "/System/Library/MediaCapture/H6ISP.mediacapture": {"opaque": DATA, "same": {"__platform_memmove": "_memmove"}},
    "/System/Library/VideoProcessors/HDR.videoprocessor": {},
    "/System/Library/VideoProcessors/QRM.videoprocessor": {"opaque": DATA},
    "/System/Library/VideoProcessors/TMBNR.videoprocessor": {},
    "/System/Library/VideoEncoders/H264H7.videoencoder": {},
}
# AVGestalt 特性表：(偏移, iPad 5 的值, 本机的值)，照 15.8.8 里两台的差别换算
NONE = "ffffffffffffff7f"
FEATURES = {"N66": (
    *((at, "00", "01") for at in (0x01, 0x04, 0x30, 0x31, 0x33, 0x40, 0x41, 0x4f, 0x52)),
    (0x03b, "01", "00"),
    (0x0b8, "6400000000000000", "fa00000000000000"),
    (0x0d8, NONE, "7800000000000000"),                                  # 1080p 120 帧
    (0x0e0, "7800000000000000", "f000000000000000"),                    # 720p 240 帧
    (0x0f8, "1e00000000000000", "3c00000000000000"),
    (0x100, NONE, "1e00000000000000"),                                  # 4K 30 帧
    (0x108, "1e00000000000000", "3c00000000000000"),
    (0x120, "1f00000000000000", "1d00000000000000"),
)}


def session(table):
    rear, = (d for d in table["AVCaptureDevices"] if d["mediaType"] == "vide" and d["position"] == 1)
    rear["stillImageNoiseReductionAndFusionScheme"] = 1


def setup(table):
    table["TuningParameters"].setdefault("Common", {}).setdefault("VideoStabilization", {})["Version"] = 2


class Camera(Patch):
    id = "rootfs.camera"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream", "rootfs.model_files")
    after = ("rootfs.model_files",)
    note = "A9 的相机插件和编码器，本机的能力表"

    def signing_inputs(self, ctx):
        return recorded(ctx, "camera")

    def cache_edits(self, ctx, cache):
        return avgestalt.cache_edits(cache, device_model(ctx), features=FEATURES)

    def apply(self, ctx, art=None):
        src, rd, mnt, stock = source(ctx), ctx.ssh, system(ctx), native(ctx)
        work, tables = src.out / "camera", DEST.format(device_model(ctx))
        done = derive.same_version(source(ctx, "j71s").shared_cache, src, LIBRARIES, work)
        for path, binary in done.items():
            macho_patch.sign(binary, *macho_patch.PAGE_4K, *macho_patch.SHA256)
            put(rd, binary, mnt + path)
        for name, change in zip(FILENAMES, (session, setup)):
            table = plistlib.loads((stock / tables / name).read_bytes())
            change(table)
            (work / name).write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
            put(rd, work / name, f"{mnt}/{tables}/{name}", 0o644)
        put(rd, stock / ADC, f"{mnt}/{ADC}", 0o644)
        record(src, "camera", [macho_patch.cdhash(binary) for binary in done.values()])
