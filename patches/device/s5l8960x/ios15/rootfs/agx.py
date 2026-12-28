"""A7 GPU 用户态放进 15.8.8：做法与 14 相同（ios14/rootfs/agx.py），这里只列 15 不一样的地方。

  - MTLTextureDescriptorPrivate 多了 compressionFootprint、compressionType，cpuCacheMode / storageMode 再后移 0x10；
  - QuartzCore 里 setDisableRunTimeCompilation 的位置不同；
  - MPS 不返回 nil，直接把 A7 按 A8 一档用：返回 nil 时 Siri 小球的光晕、阴影贴图从来没画过。
其余对过 AGXMetalA8、Metal 类型信息、编译器接口和 OpenGL 分发表，与 14 一致。
"""
from pathlib import Path
import struct

from patches.device.s5l8960x.ios13.rootfs import agx
from patches.device.s5l8960x.ios13.rootfs.agx import Agx as Base
from patches.device.s5l8960x.ios14.rootfs import agx as ios14

MOVED = {                                                        # 14 的新指令 → 15：storageMode 0xa8 → 0xb8
    0x589b4: 0xf9405f25, 0x7ec8c: 0xf9405ec5,
}
DRIVER_EDITS = tuple((offset, old, MOVED.get(offset, new)) for offset, old, new in ios14.DRIVER_EDITS)


# QuartzCore：机型不在“不压缩”名单里时 cset w8, hi → mov w8, #0（原因见 14）
NO_COMPRESSION = (0x183f62b20, struct.pack("<I", 0x1a9f97e8), struct.pack("<I", 0x52800008))

# MPSDevice::GetMPSDevice：最低一档从 Apple2（A8，0x3ea）放宽到 Apple1（A7，0x3e9）。高斯模糊在 A7 上与 CPU 结果最多差 1.62%
MPS_ACCEPTS_A7 = (0x198ed4874, struct.pack("<I", 0x52807d42), struct.pack("<I", 0x52807d22))
# SpringBoard 按有没有侧拉能力选多任务切换器：没有就用全屏版，它在 iPad 的网格样式下没有主屏↔多任务的过渡，动画当场结束。
# 能装 15 的官方 iPad 都有侧拉，走不到这里。csel → nop：总用带过渡的那个，侧拉和分屏仍然关着
SWITCHER_WITH_TRANSITIONS = (0x1b0bfe170, struct.pack("<I", 0x9a891108), struct.pack("<I", 0xd503201f))


def _cache_edits(ctx, cache):
    """关掉 IOSurface 压缩；MPS 认 A7；多任务界面有动画；摄像头放开多路输出；CoreLocation、CoreMotion 认 J72；监管图不随卡片放大；baseband 开着时改基带。"""
    from patches.device.s5l8960x.ios14.rootfs.baseband import cache_edits
    from patches.device.s5l8960x.ios15.rootfs import baseband, camera_config as camera
    from patches.device.s5l8960x.ios15.rootfs import motion
    from patches.shared.model import device_model
    from patches.shared.rootfs import regulatory_image
    enabled = "baseband" in ctx.t.get("features", ())
    return [NO_COMPRESSION, MPS_ACCEPTS_A7, SWITCHER_WITH_TRANSITIONS, *camera.cache_edits(cache, device_model(ctx)), *motion.cache_edits(ctx), *regulatory_image.cache_edits(15), *(cache_edits(cache, baseband.IOS15) if enabled else ())]


IOS15 = agx.Release(DRIVER_EDITS, 0x1dcdb0, _cache_edits, compiler_path=False, flags=("-DIOS14",), adapt=ios14._adapt,
                    sources=(ios14.ARGS_SOURCE, Path(ios14.__file__), Path(__file__)))


class Agx(Base):
    id = "rootfs.agx"
    note = "12.5.8 的 A7 Metal / OpenGL 驱动与着色器编译器放进 15.8.8"
    release = IOS15
