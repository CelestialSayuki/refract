"""15.8.8 的运动传感器：做法同 ios14/impl/rootfs/motion.py（把 J72 放回受支持的机型，并按旧格式和 M7 通信）。

和 14 的差别：
  机型分组表改成 int32 跳转表；J72（硬件枚举 0x26）两张表都落在“不支持”，借 J96（表 1）和枚举 0x3b（表 2）的分支。
  类型位、能力掩码的位置在 15 里后移过一次，13.7 的 0x7 / 0x20601 对应 15 的 0x7 / 0x40601。
  协处理器的包：运动状态 0x69、计步状态 0x41、配置 0x36（motion_replies.S 的 IOS15）。
配置包以外，15 的用户信息命令（身高体重等）也比 12 长，没有处理；14 同样没有。
"""
import struct

from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios13.rootfs import motion_replies
from patches.device.s5l8960x.ios13.rootfs.motion_replies import SOURCE

HOST, HOST_END = 0x3600, 0x3a00                                             # 加载命令之后、__text 之前
HOOKS = ((0xca7b80, 0x7101a45f, "motion_state"), (0xca7b94, 0x7101045f, "pedometer_state"),    # cmp w2, #0x69 / #0x41
         (0xc9e4ac, 0x528006c2, "configure"))                                                 # mov w2, #0x36
TYPE = bytes.fromhex("e0028052"), bytes.fromhex("e0008052")                 # mov w0, #0x17 → #7
MASK_W0 = bytes.fromhex("8042a072"), bytes.fromhex("8000a072")              # movk w0, #0x214, lsl #16 → #4
MASK_W8 = bytes.fromhex("8842a072"), bytes.fromhex("8800a072")              # movk w8, …
UNSUPPORTED = struct.pack("<i", 16)
PROVIDER, CAPABILITY = struct.pack("<i", 0xb4), struct.pack("<i", 0x2dc)


def _platform(ctx, kind, provider, mask, mask_bytes, capability):
    """kind / mask = 两处常数；provider / capability = 两张跳转表里枚举 0x26（J72）的项，别的机型按枚举挪。"""
    shift = (ctx.t["device"]["cl_platform"] - 0x26) * 4
    provider, capability = provider + shift, capability + shift
    return ((kind, *TYPE), (provider, UNSUPPORTED, PROVIDER), (mask, *mask_bytes), (capability, UNSUPPORTED, CAPABILITY))


def cache_edits(ctx):
    return (*_platform(ctx, 0x187328118, 0x18737cc58, 0x18737d37c, MASK_W8, 0x18737d560),      # CoreLocation
            *_platform(ctx, 0x18cc4b3a8, 0x18cd8286c, 0x18cc52ce4, MASK_W8, 0x18cd82cec))      # CoreMotion


def build_locationd(ctx):
    return motion_replies.build(ctx, [*_platform(ctx, 0x363744, 0x363944, 0x3640b0, MASK_W0, 0x364260),
                                      *motion_replies.edits(HOST, HOST_END, HOOKS, IOS15=None)])


class Motion(SourceOverlay):
    id = "rootfs.motion"
    feature = "core"
    note = "locationd 的 J72 机型与 M7 旧格式包"
    items = (SourceItem(source="patch:motion", dest=SOURCE, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_locationd(ctx)
