"""A7 GPU 用户态放进 15.8.8：做法与 14 相同（ios14/rootfs/agx），这里只列 15 不一样的地方。

  - MTLTextureDescriptorPrivate 多了 compressionFootprint、compressionType，cpuCacheMode / storageMode 再后移 0x10；
  - QuartzCore 里 setDisableRunTimeCompilation 的位置不同；
  - QuartzCore 不问屏幕就把转 180° 的视频层交给显示驱动，A7 不收；
  - MPS 不返回 nil，直接把 A7 按 A8 一档用：返回 nil 时 Siri 小球的光晕、阴影贴图从来没画过。
其余对过 AGXMetalA8、Metal 类型信息、编译器接口和 OpenGL 分发表，与 14 一致。
"""
from pathlib import Path
import struct

from patches.device.s5l8960x.ios14.rootfs import agx as ios14
from patches.device.s5l8960x.rootfs.agx import agx, driver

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

# QuartzCore AppleCLCDDisplay::display_supports_rotation_p：12 问屏幕支不支持，15 只在转 90°（第 2 位）时问，翻转、转 180° 一律答支持。
# A7 的图层只能上下翻转（H6ADBE0 的 verify_swap_hal 只收 0 和 4，QuartzCore 送的是值 × 2），转 180° 送 6，整帧被拒
# （verify_swap failed）；画面的 IOFence 等不到，显卡每次卡满 5 秒后复位。tst w21, #4 → #7：转了就问，和 12 一样改走别的办法
ASK_BEFORE_ROTATING = (0x183f7fcfc, struct.pack("<I", 0x721e02bf), struct.pack("<I", 0x72000abf))


class Agx(agx.Agx):
    id = "rootfs.agx"
    release = driver.Release(DRIVER_EDITS, 0x1dcdb0, (NO_COMPRESSION, MPS_ACCEPTS_A7, SWITCHER_WITH_TRANSITIONS, ASK_BEFORE_ROTATING),
                             compiler_path=False, flags=("-DIOS14",), adapt=ios14.adapt,
                             sources=(ios14.ARGS_SOURCE, Path(ios14.__file__), Path(__file__)))
