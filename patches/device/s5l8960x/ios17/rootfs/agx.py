"""A7 GPU 用户态放进 17.7.12：做法与 16 相同（ios16/rootfs/agx.py），这里只列 17 不一样的地方。

  - QuartzCore 不再调用 setDisableRunTimeCompilation:，改成加载预编译管线包；包里没有 A7，查不到就退出（PRECOMPILED）；
  - MTLTextureDescriptorPrivate 插进 colorSpaceConversionMatrix：storageMode 0xb8→0xc0。对过 16.7.16 和 17.7.12 的 Metal 类型信息，
    驱动读到的私有结构里只有它挪了位置，其余改动沿用 16 的；
  - LLVM 的 raw_string_ostream 换了布局、没了析构函数：转接层另走一支（agx_compiler_shim.c 的 IOS17）。
"""
from pathlib import Path
import struct

from patches.device.s5l8960x.ios16.rootfs import agx as ios16
from patches.device.s5l8960x.rootfs.agx import agx
from patches.system.ios17.rootfs import gpu_compat

MOVED = {                                                        # 16 的新指令 → 17：storageMode 0xb8 → 0xc0
    0x589b4: 0xf9406325, 0x7ec8c: 0xf94062c5,
}
DRIVER_EDITS = tuple((offset, old, MOVED.get(offset, new)) for offset, old, new in ios16.DRIVER_EDITS)

MPS_ACCEPTS_A7 = (0x1dff03a6c, struct.pack("<I", 0x52807d42), struct.pack("<I", 0x52807d22))
# QuartzCore 把 A7 按 A8 算（system/ios17/rootfs/gpu_compat.py）。对过 12.5.8 里的各张名单，A7 和 A8 只有这一项不同：
# 视频单独占一个显示层时换不换像素格式，A8、A8X 是 2（换），A7 是 0（不换）
DISPLAY_LAYER_FORMAT = (0x18958f280, struct.pack("<I", 0x52800048), struct.pack("<I", 0x52800008))
# 全屏视频转 180° 或左右翻转时也问屏幕支不支持（原因见 rootfs/agx/driver.py 的 ask_before_half_turn）。17 的 AppleInternalDisplay
# 把标志读成一个字节：tst w21, #4；mov；ldrb w8；ccmp；cset → tst w21, #1；ccmp w21, #4；mov；ldrb w8；csinc w0, w8, wzr, hs
ASK_BEFORE_HALF_TURN = (0x1894a658c, struct.pack("<5I", 0x721e02bf, 0x528d7bc8, 0x38686a68, 0x7a401900, 0x1a9f07e0),
                        struct.pack("<5I", 0x720002bf, 0x7a440aa2, 0x528d7bc8, 0x38686a68, 0x1a9f2500))

# QuartzCore 在虚拟机上不加载预编译管线包（日志 Precompiled pipelines disabled on unsupported hardware），全部现场编译。A7 也走这条：
# 包里只有 A8 以后的，查不到就报 Failed to find reflection in binary archives，backboardd 退出。cbz w8, <加载> → nop
PRECOMPILED = (0x1895523ac, struct.pack("<I", 0x34000288), struct.pack("<I", 0xd503201f))

# 壁纸快照不打散（原因见 ios16/rootfs/agx.py）。17 有两份 defaultATX：PosterBoardServices、PaperBoardUI
NO_TWIDDLE = tuple((address, struct.pack("<I", 0x52800023), struct.pack("<I", 0x52800003))
                   for address in (0x1a82b6e78, 0x1b7ecf384))


class Agx(agx.Agx):
    id = "rootfs.agx"
    release = ios16.RELEASE._replace(driver_edits=DRIVER_EDITS, runtime_compilation=None, flags=("-DIOS14", "-DIOS17"), cache_edits=(MPS_ACCEPTS_A7, DISPLAY_LAYER_FORMAT, ASK_BEFORE_HALF_TURN, PRECOMPILED, *NO_TWIDDLE),
                                     sources=(*ios16.RELEASE.sources, Path(__file__)), located=gpu_compat.cache_edits)
