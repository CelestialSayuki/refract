"""17 的系统库默认 GPU 至少是 A10（和 tvOS 的 A8）。

QuartzCore 按芯片号决定用不用画布压缩、垂直同步方式、10 位颜色、顶点精度和显示控制器的限制。16 的名单里 A8X 和 A8 总在一起，17 只剩 A8，
A8X、A7 都被当成新芯片：画布按压缩格式分配，分配不出来就黑屏。名单里有 A8 的几处改成直接按 A8 算。

表盘和表盘库的 XR 像素格式换成 8 位的，原因见 system/ios16/rootfs/gpu_compat.py。

NanoUniverse：17 里 BGR10_XR_sRGB 常数有 14 处（16 是 5 处），全部是管线生成方法的 pixelFormat0 参数
（13 处 _generatePipelineVshName:…、1 处 …Tsh…），全改。离屏纹理没有这个常数，格式来自外面传入的 drawable。
PridePoster 在 17 的缓存里没有这个镜像；缓存外的 17 新壁纸扩展没扫。
"""
import struct

from patches.lib.epitaxy import isa
from patches.system.ios16.rootfs import gpu_compat as ios16

UNIVERSE = ios16.FRAMEWORKS + "NanoUniverse.framework/NanoUniverse"
WORDS = (*(row for row in ios16.WORDS if row[0].endswith("/ClockKitUI")),
         (UNIVERSE, 0x52804567, 0x52800a27, 13, "管线颜色附件 BGR10_XR_sRGB→BGRA8Unorm_sRGB"),
         (UNIVERSE, 0x52804563, 0x52800a23, 1, "tile 管线颜色附件 BGR10_XR_sRGB→BGRA8Unorm_sRGB"))


CHIP_ID = 0x18da70b78                       # MGGetSInt64Answer("ChipID") 的桩
CHIP_ID_CALLS = (
    0x189572654,                            # CADeviceUseVBL
    0x1895757f4,                            # CADeviceSupportsCIF10
    0x189583fd0,                            # CADeviceUseCompression
    0x1895856ec,                            # CADeviceVertexCoordinateSubpixelBits
    0x18958e5f8, 0x18958f264,               # AppleDisplay::update_display_limits
    0x189672a98,                            # CADeviceDisplaySupportsEDRFactor
    0x189673774,                            # CADeviceDisplayNeedsW40aWorkaround
    0x189673ba0,                            # CADeviceHasHeadroomDependentGamma
)


def cache_edits(index):
    return [*((at, struct.pack("<I", isa.bl(at, CHIP_ID)), struct.pack("<I", 0x528e0000)) for at in CHIP_ID_CALLS),      # mov w0, #0x7000
            *ios16.pixel_formats(index, WORDS)]
