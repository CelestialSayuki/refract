"""A7 GPU 用户态放进 14.8：做法与 13 相同（ios13/rootfs/agx.py），这里只列 14 不一样的地方。

  - 14 的 MTLCompiler 只要求插件路径在 PrivateFrameworks 的某个 .framework 里，不用再改字符串；
  - 14 的 LLVM 换成 10，交给 12 的编译器前先写成 3902 格式的 bitcode（agx_compiler_shim.c 的 IOS14）；
  - 新建资源的参数在 +0x38 插了 8 字节（agx_args14.S；GL 库走 opengl_accelerator_shim.c 的 IOS14）；
  - MTLTargetDeviceArch 的首字段从 4 字节变 8 字节，名字指针移到 +0x10；
  - CoreAnimation 默认开 IOSurface 压缩，只对名单里的机型关；A7 不支持却不在名单里，画布分配不出来，一直黑屏；
  - MPS 从来不支持 A7，建滤镜时直接 abort；14 新加的 Siri 小球（SUICOrbView）不检查就建，SpringBoard 反复崩；
  - 几个描述符又往后挪了 8 字节；-isVertexEnabled 删了（12 里初值就是开，14 没有关掉它的办法），按开处理。
偏移都对照 14.8 的 AGXMetalA8 与 Metal 类型信息。
"""
from pathlib import Path
import struct
import tempfile

from core import log
from core.assembly import assemble
from patches.device.s5l8960x.ios13.rootfs import agx
from patches.device.s5l8960x.ios13.rootfs.agx import Agx as Base
from patches.lib.epitaxy import isa

ARGS_SOURCE = Path(__file__).with_name("agx_args14.S")
ARGS, ARGS_END = 0xab010, 0xac000                                # __TEXT 末尾空白，前 16 字节是 13 起用的默认 swizzle
SUPER, SEND, CREATE = 0x9054c, 0x90540, 0x8ffe8                  # objc_msgSendSuper2 / objc_msgSend / IOAccelResourceCreate 的桩
CALLS = (                                                        # (bl 的位置, 原目标, 改跳到哪个入口)
    (0x02f50, SUPER, "super_R7_S0"), (0x02fa4, SUPER, "super_S0_S8"),           # AGXBuffer
    (0x03048, SUPER, "super_S0_S8"), (0x030d0, SUPER, "super_R4_R5"), (0x03db4, CREATE, "create_R1_R2"),
    (0x05348, SUPER, "super_S18_S20"), (0x053ec, SUPER, "super_S0_S8"),         # AGXTexture
    (0x055e4, SUPER, "super_S18_S20"), (0x05678, SUPER, "super_S0_S8"),
    (0x05bdc, SUPER, "super_R7_S0"), (0x05dcc, SUPER, "super_S0_S8"),
    (0x15124, SEND, "send_R4_R5"),                                              # 资源池
    (0x4cba0, SUPER, "super_R5_R6"),                                            # AGXA7Heap
)
MOVED = {                                                        # 13 的新指令 → 14：storageMode 0xa0 → 0xa8
    0x589b4: 0xf9405725, 0x7ec8c: 0xf94056c5,
}
DRIVER_EDITS = (
    *((offset, old, MOVED.get(offset, new)) for offset, old, new in agx.DRIVER_EDITS),
    # MTLRenderPipelineDescriptorPrivate：sampleCount 0xa0 → 0xa8，colorSampleCount 0xc0 → 0xc8
    (0x219d0, 0xf9405260, 0xf9405660),
    (0x219ec, 0xf9406260, 0xf9406660),
    (0x21e68, 0x9401b9b6, 0x52800020),   # bl isVertexEnabled → mov w0, #1
    (0x2297c, 0x9401b6f1, 0x52800020),
    # MTLTargetDeviceArch 原来占 +0x388 起 16 字节，14 要 24 字节：设备结构加大 0x18，挪到末尾 +0x3d8
    (0x143f8, 0x52807b00, 0x52807e00),   # mov w0, #0x3d8 → #0x3f0（operator new 的大小；0x14a18 那个同样大小的是别的对象）
    (0x185d8, 0x2a1903e9, 0xf901f27f),   # mov w9, w25 → str xzr, [x19, #0x3e0]（中间的字段，苹果也填 0）
    (0x185dc, 0xf901c669, 0xf901ee79),   # subType：str x9, [x19, #0x388] → str x25, [x19, #0x3d8]
    (0x185e0, 0xf901ca68, 0xf901f668),   # 名字：str x8, [x19, #0x390] → #0x3e8
    (0x15858, 0x910e2100, 0x910f6100),   # -targetDeviceInfo：add x0, x8, #0x388 → #0x3d8
)
# 14 删了这个类，A7 驱动只在建它时用到，14 没有任何调用者；绑定改到它的父类，否则整个驱动装不上
GONE, PARENT = b"MTLIOAccelFragmentRenderCommandEncoder\0", b"MTLIOAccelCommandEncoder\0"
SET_TYPE_POINTER = b"\x51"                                       # 绑定操作码，重复执行没有效果，用来填空


def _adapt(data):
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(ARGS_SOURCE, Path(work) / "args.o",
                                 {name: hex(value - ARGS) for name, value in (("SUPER", SUPER), ("SEND", SEND), ("CREATE", CREATE))})
    if len(code) > ARGS_END - ARGS or any(data[ARGS:ARGS_END]):
        log.die("AGXMetalA7 的 __TEXT 末尾放不下 agx_args14.S")
    data[ARGS:ARGS + len(code)] = code
    for offset, target, entry in CALLS:
        if struct.unpack_from("<I", data, offset)[0] != isa.bl(offset, target):
            log.die(f"AGXMetalA7+{offset:#x} 不是预期的调用")
        struct.pack_into("<I", data, offset, isa.bl(offset, ARGS + symbols[entry]))
    for prefix in (b"_OBJC_CLASS_$_", b"_OBJC_METACLASS_$_"):
        old = prefix + GONE
        if old not in data:
            log.die(f"AGXMetalA7 没有绑定 {old[:-1].decode()}")
        data[:] = data.replace(old, (prefix + PARENT).ljust(len(old), SET_TYPE_POINTER))


# QuartzCore：机型不在“不压缩”名单里时 mov w8, #1 → #0
NO_COMPRESSION = (0x18367ba44, struct.pack("<I", 0x52800028), struct.pack("<I", 0x52800008))


# MPS 按 GPU family 判断支持与否：改成让它把 A7 按 A8 一档用（mov w2, #1002 → #1001），Siri 小球的模糊贴图才有内容
MPS_ACCEPTS_A7 = (0x1950d6880, struct.pack("<I", 0x52807d42), struct.pack("<I", 0x52807d22))


def mps_returns_nil(address, cbz=0x34000180):
    """-[MPSKernel sharedInitWithDevice:] 发现 GPU 不支持时原来报错并 abort，改成总是走返回 nil 的分支（cbz w0 → b）。"""
    return address, struct.pack("<I", cbz), struct.pack("<I", 0x14000000 | cbz >> 5 & 0x7ffff)


def _cache_edits(ctx, cache):
    """关掉 IOSurface 压缩和空闲画面；MPS 认 A7；摄像头放开多路输出；CoreLocation、CoreMotion 认 J72；监管图不随卡片放大；baseband 开着时改基带。"""
    from patches.device.s5l8960x.ios14.rootfs import baseband, camera_config as camera
    from patches.device.s5l8960x.ios14.rootfs import motion
    from patches.shared.rootfs import regulatory_image
    enabled = "baseband" in ctx.t.get("features", ())
    return [NO_COMPRESSION, agx.no_idle_surface(0x183763f88), MPS_ACCEPTS_A7, *camera.cache_edits(cache), *motion.cache_edits(ctx), *regulatory_image.cache_edits(14), *(baseband.cache_edits(cache, baseband.IOS14) if enabled else ())]


IOS14 = agx.Release(DRIVER_EDITS, 0x11761c, _cache_edits, compiler_path=False, flags=("-DIOS14",), adapt=_adapt,
                    sources=(ARGS_SOURCE, Path(__file__)))


class Agx(Base):
    id = "rootfs.agx"
    note = "12.5.8 的 A7 Metal / OpenGL 驱动与着色器编译器放进 14.8"
    release = IOS14
