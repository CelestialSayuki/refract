"""iOS 16 系统代码默认 GPU 是 A11+：两张锁屏壁纸在 A8（AGXMetalA8）上崩溃（dyld shared cache 补丁）。

天文（AegirPoster，第 45 轮 25 次）：-[CLKUIMetalQuadView initWithFrame:…colorSpace:] 按色彩空间选
CAMetalLayer 像素格式，宽色域分支给 XR 格式（BGRA10_XR / BGRA10_XR_sRGB / BGR10_XR_sRGB），A8 不支持，
-[CAMetalLayer setPixelFormat:] 抛异常。N56 屏幕只有 sRGB：三个 XR 分支改成对应 8 位格式；
NanoUniverse -[NUNIAegirResourceManager] 5 处建渲染管线时颜色附件 0 写死 BGR10_XR_sRGB，同改 BGRA8Unorm_sRGB
（与图层格式一致）。
彩虹（PridePosterExtension，18 次）：粒子 compute 两处 dispatchThreads:(4096,1,1) threadsPerThreadgroup:(32,1,1)，
A8 驱动对非均匀派发抛 "API is not supported"。4096 正好是 32 的倍数，改成等价的
dispatchThreadgroups:(128,1,1) threadsPerThreadgroup:(32,1,1)（选择子用 cache 里唯一化的那份 0x182fe7f17，
70 处引用）。驱动层另有通用补丁（rootfs/agx _nonuniform），这里保留精确等价的改法。
"""
import struct

EDITS = (   # (地址, 原指令, 新指令, 说明)
    (0x1c17334fc, 0xd2804568, 0xd2800a28, "ClockKitUI BGR10_XR_sRGB→BGRA8Unorm_sRGB"),
    (0x1c1733514, 0xd2804528, 0xd2800a28, "ClockKitUI BGRA10_XR_sRGB→BGRA8Unorm_sRGB"),
    (0x1c173352c, 0xd2804508, 0xd2800a08, "ClockKitUI BGRA10_XR→BGRA8Unorm"),
    (0x1ee94bde4, 0x52804567, 0x52800a27, "NanoUniverse Aegir 管线颜色附件 BGR10_XR_sRGB→BGRA8Unorm_sRGB"),
    (0x1ee94be5c, 0x52804567, 0x52800a27, "同上"),
    (0x1ee94bed4, 0x52804567, 0x52800a27, "同上"),
    (0x1ee94bfc0, 0x52804567, 0x52800a27, "同上"),
    (0x1ee94c084, 0x52804567, 0x52800a27, "同上"),
    (0x205a8b0a0, 0x52820000, 0x52801000, "PridePoster 线程数 4096 → 线程组数 128"),
    (0x205a8b0c8, 0xf0be4889, 0x90beaae9, "PridePoster 选择子页 → dispatchThreadgroups:threadsPerThreadgroup:"),
    (0x205a8b0cc, 0x91075921, 0x913c5d21, "PridePoster 选择子页内偏移"),
    (0x205a8b378, 0x52820000, 0x52801000, "PridePoster 线程数 4096 → 线程组数 128"),
    (0x205a8b3a0, 0xf0be4889, 0x90beaae9, "PridePoster 选择子页"),
    (0x205a8b3a4, 0x91075921, 0x913c5d21, "PridePoster 选择子页内偏移"),
)


def file_edits(data, model="N56"):
    """给一个子缓存文件的字节，返回落在它映射里的 [(文件偏移, 旧, 新)]。

    这些是 GPU 驱动/壁纸渲染的改法，跟机型无关；model 只是与其它 cache 模块对齐参数。
    """
    off, count = struct.unpack_from("<II", data, 0x10)
    maps = [struct.unpack_from("<QQQ", data, off + 32 * i) for i in range(count)]
    out = []
    for va, old, new, _ in EDITS:
        for address, size, fileoff in maps:
            if address <= va and va + 4 <= address + size:
                out.append((fileoff + va - address, struct.pack("<I", old), struct.pack("<I", new)))
    return out


def apply(data, model="N56"):
    """在 bytearray 上打补丁（已打过的跳过），返回打了的条数。"""
    done = 0
    for pos, old, new in file_edits(data, model):
        cur = bytes(data[pos:pos + 4])
        if cur == new:
            continue
        if cur != old:
            raise ValueError(f"dyld cache {pos:#x}: 内容不是预期的原指令")
        data[pos:pos + 4] = new
        done += 1
    return done
