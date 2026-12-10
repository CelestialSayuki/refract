"""AVGestalt 机型表没有 N56：把 iPad 5（J71s）条目改成 N56 并按 N56 的相机能力改值（dyld shared cache 补丁）。

AVFCapture AVGestaltGetDeviceFeatures 用 HardwareModel（"N56"）在 _devices（0x1d76b02f0，41 项 {名字, 特性表}）里
按 "-" 拆名字查找；查不到时所有 AVGQ* 问题都没有答案，相机 App 只剩前置、没有录像（15 上同样的问题，见
patches/n56/shared/impl/rootfs/camera_config.py）。16 没有 N66 条目了，改用同代（A9）的 J71s 条目：
名字 "J71s-J72s-J71t-J72t" → "N56-J72s-J71t-J72t"；特性表（0x138 字节，在 .dylddata 子缓存）里
15 也有的键取 15 上 N56 用的值（N66 条目去掉 N56 没有的能力），16 新增的键保留 J71s 的值（A9 级别，
Bravo/Cinematic/ProRes 等都是 0），广角等效焦距改成 29mm。
特性表布局由 AVGestaltGetDeviceFeatures 的读取偏移得出（15：0xd8 字节，16：0x138 字节）。
"""
import struct

_J71S = 0x1d76b23f8          # _J71s_J72s_J71t_J72t
_NAME = 0x19f1384ef          # "J71s-J72s-J71t-J72t"
# 机型只影响 _devices 里的名字（19 字节机型名 + 2 个 NUL，与 N56 版同长）。
# 能力值与 N56 相同：15 的实现（camera_config.avgestalt_edits）对 N61 也只换名字。
MODELS = {
    "N56": b"N56-J72s-J71t-J72t\0\0",
    "N61": b"N61-J72s-J71t-J72t\0\0",
}

EDITS = (
    (_NAME, b"J71s-J72s-J71t-J72t\0", b"N56-J72s-J71t-J72t\0\0", "_devices 名字"),
    (_J71S + 0x001, "00", "01", "CameraFlashCapability"),
    (_J71S + 0x002, "01", "00", "CameraFrontFlashCapability"),
    (_J71S + 0x004, "00", "01", "CameraLiveEffectsCapability"),
    (_J71S + 0x031, "00", "01", "FrontFacingCameraBurstCapability"),
    (_J71S + 0x03b, "01", "00", "MedusaOverlayAppCapability"),
    (_J71S + 0x03f, "01", "00", "PipelinedStillImageProcessingCapability"),
    (_J71S + 0x040, "00", "01", "RearFacingCamera60fpsVideoCaptureCapability"),
    (_J71S + 0x041, "00", "01", "RearFacingCameraAutoHDRCapability"),
    (_J71S + 0x050, "01", "00", "SupportsIrisCapture"),
    (_J71S + 0x052, "00", "01", "VideoStillsCapability"),
    (_J71S + 0x0b8, "6400000000000000", "fa00000000000000", "FrontFacingCameraStillDurationForBurst"),
    (_J71S + 0x0e0, "7800000000000000", "f000000000000000", "RearFacingCameraHFRVideoCapture720pMaxFPS"),
    (_J71S + 0x0f8, "1e00000000000000", "3c00000000000000", "RearFacingCameraVideoCapture1080pMaxFPS"),
    (_J71S + 0x108, "1e00000000000000", "3c00000000000000", "RearFacingCameraVideoCapture720pMaxFPS"),
    (_J71S + 0x120, "1f00000000000000", "1d00000000000000", "RearFacingWideCameraFocalLengthIn35mm"),
)


def edits(model="N56"):
    """把 EDITS 里的名字换成该机型（其余条目两机型相同）。"""
    if model not in MODELS:
        raise ValueError("unsupported avgestalt model: " + model)
    return (EDITS[0][:2] + (MODELS[model],) + EDITS[0][3:],) + EDITS[1:]


def _edits(model="N56"):
    for va, old, new, _ in edits(model):
        yield va, (old if isinstance(old, bytes) else bytes.fromhex(old)), \
            (new if isinstance(new, bytes) else bytes.fromhex(new))


def file_edits(data, model="N56"):
    """给一个子缓存文件的字节，返回落在它映射里的 [(文件偏移, 旧, 新)]。"""
    off, count = struct.unpack_from("<II", data, 0x10)
    maps = [struct.unpack_from("<QQQ", data, off + 32 * i) for i in range(count)]
    out = []
    for va, old, new in _edits(model):
        for address, size, fileoff in maps:
            if address <= va and va + len(old) <= address + size:
                out.append((fileoff + va - address, old, new))
    return out


def apply(data, model="N56"):
    """在 bytearray 上打补丁（已打过的跳过），返回打了的条数。"""
    done = 0
    for pos, old, new in file_edits(data, model):
        cur = bytes(data[pos:pos + len(old)])
        if cur == new:
            continue
        if cur != old:
            raise ValueError(f"dyld cache {pos:#x}: 内容不是预期的原值")
        data[pos:pos + len(new)] = new
        done += 1
    return done
