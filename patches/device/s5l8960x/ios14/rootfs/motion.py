"""14.8 的运动传感器：把 J72 放回受支持的机型，并按旧格式和 M7 通信。

机型：CLPlatformInfo 把 J72 认成硬件枚举 0x26，但两张分组表（见 t7000/ios14/impl/rootfs/motion_platform.py）里它都落到
“Old hardware is not supported”。13.7 里 J72 的协处理器类型位是 0x7、能力掩码是 0x20601（两版 locationd 的这两个函数各跑一遍得到，
J96、N56 的结果与已知值一致）。14.8 没有哪一组给出这两个值，所以借 J96（表 1）和枚举 0x3b（表 2）的分支，把里面的常数改掉：
这些机型不会用到这份系统。同样的代码 CoreLocation、CoreMotion 里还有两份，一起改。

协处理器的包：运动、计步状态的长度与 13 相同；配置包 14 是 0x31 字节（motion_replies.S 的 IOS14）。
"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios13.rootfs import motion_replies
from patches.device.s5l8960x.ios13.rootfs.motion_replies import SOURCE

HOST, HOST_END = 0x3200, 0x35f0                                             # 加载命令之后、__text 之前
HOOKS = ((0xb8ca4c, 0x71019c5f, "motion_state"), (0xb8ca60, 0x7101045f, "pedometer_state"),    # cmp w2, #0x67 / #0x41
         (0xb833c4, 0x52800622, "configure"))                                                 # mov w2, #0x31
TYPE = bytes.fromhex("e0028052"), bytes.fromhex("e0008052")                 # mov w0, #0x17 → #7
MASK = bytes.fromhex("ca10a072"), bytes.fromhex("4a00a072")                 # movk w10, #0x86, lsl #16 → #2


def _platform(ctx, kind, type_table, mask, mask_table, group):
    """kind / mask = 两处常数；*_table = 分组表，按机型枚举取一格；group = 表 2 里枚举 0x3b 的那一组（表 1 里 J96 那组三份都是 0x1c）。"""
    hardware = ctx.t["device"]["cl_platform"]
    return ((kind, *TYPE), (type_table + hardware, b"\x00", b"\x1c"), (mask, *MASK), (mask_table + hardware, b"\x00", bytes([group])))


def cache_edits(ctx):
    return (*_platform(ctx, 0x185f77140, 0x185fa814e, 0x185f77748, 0x185fa8200, 0xa7),       # CoreLocation
            *_platform(ctx, 0x18ac3146c, 0x18ad43a86, 0x18ac31a74, 0x18ad43b38, 0xa7))       # CoreMotion


def build_locationd(ctx):
    return motion_replies.build(ctx, [*_platform(ctx, 0x300eec, 0xfdcbbf, 0x301524, 0xfdcc71, 0xa3),
                                      *motion_replies.edits(HOST, HOST_END, HOOKS, IOS14=None)])


class Motion(SourceOverlay):
    id = "rootfs.motion"
    feature = "core"
    note = "locationd 的 J72 机型与 M7 旧格式包"
    items = (SourceItem(source="patch:motion", dest=SOURCE, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_locationd(ctx)
