"""A7 GPU 用户态放进 16.7.16：做法与 15 相同（ios15/rootfs/agx.py），这里只列 16 不一样的地方。

  - MTLRenderPassDescriptorPrivate 插进 skipEmptyTilesOnClearEnabled：ditherEnabled 0x29→0x2a、openGLModeEnabled 0x2a→0x2b；
  - 协议多要求一个稀疏纹理方法（agx_compat.c）；
  - 系统缓存在 SystemOS cryptex 里；内核只认 4K 代码页，全部重签；
  - 系统代码默认 GPU 是 A11 以上，表盘的像素格式等同 A8 一起改（system/ios16/rootfs/gpu_compat.py）。
依据：12.5.8、15.8.8、16.7.16 的 Metal 类型信息里，驱动内联读到、15 之后又挪了位置的只有上面两个字段（管线描述符
从 vertexBuffers 起也后移了，驱动的管线创建函数里没读到那一段）。OpenGL ES 的 457 个派发偏移与 12 相同。
请求格式、基类构造参数在 16 上没有另外核对。
"""
from pathlib import Path
import struct

from core.iosbuild import build_macho, classic_fixups
from patches.device.s5l8960x.ios14.rootfs import agx as ios14
from patches.device.s5l8960x.ios15.rootfs import agx as ios15
from patches.device.s5l8960x.rootfs.agx import agx, driver
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch
from patches.system.ios16.rootfs import gpu_compat
from patches.system.ios16.rootfs.common import source

COMPAT = f"{driver.DRIVER}/refract-agx.dylib"
COMPAT_SOURCE = Path(__file__).with_name("agx_compat.c")
DRIVER_EDITS = (*ios15.DRIVER_EDITS,
    (0x3a748, 0x3940aa88, 0x3940ae88),      # ldrb w8,  [x20, #0x2a → #0x2b]  openGLModeEnabled
    (0x4cd28, 0x3940a808, 0x3940ac08),      # ldrb w8,  [x0,  #0x2a → #0x2b]
    (0x4cf4c, 0x3940a808, 0x3940ac08),
    (0x3a7a0, 0x3940a68e, 0x3940aa8e),      # ldrb w14, [x20, #0x29 → #0x2a]  ditherEnabled
    (0x3a804, 0x3940a691, 0x3940aa91),      # ldrb w17, [x20, #0x29 → #0x2a]
)


# QuartzCore 关画布压缩、MPS 把 A7 按 A8 一档用，同 14、15
NO_COMPRESSION = (0x1882fb578, struct.pack("<I", 0x1a9f97e8), struct.pack("<I", 0x52800008))
MPS_ACCEPTS_A7 = (0x1d36786a8, struct.pack("<I", 0x52807d42), struct.pack("<I", 0x52807d22))
# 16 新增的胶片颗粒名单里也没有 A7，会当成支持；这里读到的芯片号换成 A8 的（bl MGGetSInt64Answer → mov w0, #0x7000）
NO_FILM_GRAIN = (0x18844bd44, struct.pack("<I", isa.bl(0x18844bd44, 0x18db4c7a8)), struct.pack("<I", 0x528e0000))
ASK_BEFORE_HALF_TURN = driver.ask_before_half_turn(0x1883114ec, 0x9127ca69, 0xf9400129, 0xd3504129)     # 位在 [x19, #0x9f2] 的第 16 位
# 壁纸快照固定存成预打散的 ASTC（+[PBUIImageOnDiskFormat defaultATX]），打散要显卡的纹理布局，A7 没有 ASTC，拿到空布局，
# 存出空数据，读的时候越界。改成不打散（mov w3, #1 → #0），ImageIO 用 CPU 读写
NO_TWIDDLE = (0x1b0bbd248, struct.pack("<I", 0x52800023), struct.pack("<I", 0x52800003))


def adapt(data):
    ios14.adapt(data)
    macho_patch.add_library(data, COMPAT)


def system(ctx):
    return source(ctx).image("cryptex_os")


def finish(root):
    build_macho(COMPAT_SOURCE, root / COMPAT, "16.0", "-Os", dylib=f"/{COMPAT}",
                cflags=("-Wall", "-Werror", "-lobjc", *classic_fixups(), "-Wl,-no_warn_inits"))
    for path in driver.products(root, RELEASE):         # identifier 与授权沿用抽出时签好的
        macho_patch.sign(Path(path), *macho_patch.PAGE_4K, *macho_patch.SHA256, macho_patch.PRESERVE)


RELEASE = driver.Release(DRIVER_EDITS, 0x20465c, (NO_COMPRESSION, MPS_ACCEPTS_A7, NO_FILM_GRAIN, ASK_BEFORE_HALF_TURN, NO_TWIDDLE), compiler_path=False, flags=("-DIOS14",), adapt=adapt,
                         sources=(ios14.ARGS_SOURCE, Path(ios14.__file__), COMPAT_SOURCE, Path(__file__)), system=system,
                         located=gpu_compat.cache_edits, finish=finish, extra=(COMPAT,))


class Agx(agx.Agx):
    id = "rootfs.agx"
    release = RELEASE
