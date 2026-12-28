"""A7 iPad 的运动传感器：把本机放回受支持的机型，并按旧格式和 M7 通信。

协处理器  新系统不带 M7（Oscar1）固件，用 12.5.8 那份（model_files）。13 起改了几种包的长度，长度不符的一方会整包丢掉：
  命令 4 供电状态  2 → 4         13 在“接着电源”后面多发“充满”和充电器类别；按 12 只发前 2 字节
  命令 6 配置      0x2f → 0x2e   去掉了 captureMode；M7 不收短包，动作识别和计步从没开过
  回包 3 运动状态  0x5d → 0x67
  回包 4 计步状态  0x3d → 0x41
回包 0x20（0xbd → 0xb5）、0x29（0x31 → 0x45）长度也不同，没有转换（用途没查清）。发出的配置补回 captureMode，收到的旧包补成新布局
（新增字段填 0）再走原来的处理函数。14 的配置包是 0x31 字节；15 是运动 0x69、计步 0x41、配置 0x36。15 的用户信息命令（身高体重等）
也比 12 长，没有处理；14 同样没有。实现在 motion_replies.S，放在加载命令之后、__text 之前的空隙里。

机型  CLPlatformInfo 把 J72 认成硬件枚举 0x26。13.7 还支持：协处理器类型位 0x7、能力掩码 0x20601（两版 locationd 的这两个函数各跑一遍
得到，J96、N56 的结果与已知值一致）。14 起两张分组表（见 device/t7000/rootfs/motion.py）里都落到“Old hardware is not supported”，
也没有哪一组给得出这两个值，所以借 J96（表 1）和枚举 0x3b（表 2）的分支，把里面的常数改掉：这些机型不会用到这份系统。
14 的表每项 1 字节；15 是 int32 跳转表，掩码的位置也后移过一次，对应 0x40601。同样的代码 CoreLocation、CoreMotion 里还有两份，一起改。
"""
import struct
import tempfile
from pathlib import Path

from core.assembly import assemble
from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.model import hw
from patches.lib.userland import macho_patch

SOURCE = "usr/libexec/locationd"
J72 = 0x26
# 转接代码的位置和三处跳转：(文件偏移, 原指令, motion_replies.S 的入口)
REPLIES = {
    "ios13": ((0x3000, 0x31c0), ((0x9fa3d0, 0x71019c5f, "motion_state"), (0x9fa3e4, 0x7101045f, "pedometer_state"),     # cmp w2, #0x67 / #0x41
                                 (0x9f1578, 0x528005c2, "configure"))),                                                  # mov w2, #0x2e
    "ios14": ((0x3200, 0x35f0), ((0xb8ca4c, 0x71019c5f, "motion_state"), (0xb8ca60, 0x7101045f, "pedometer_state"),
                                 (0xb833c4, 0x52800622, "configure"))),                                                  # mov w2, #0x31
    "ios15": ((0x3600, 0x3a00), ((0xca7b80, 0x7101a45f, "motion_state"), (0xca7b94, 0x7101045f, "pedometer_state"),     # cmp w2, #0x69 / #0x41
                                 (0xc9e4ac, 0x528006c2, "configure"))),                                                  # mov w2, #0x36
}
POWER = 0x8498ec, struct.pack("<I", 0x52800082), struct.pack("<I", 0x52800042)      # 13 的命令 4：mov w2, #4 → #2

TYPE = bytes.fromhex("e0028052"), bytes.fromhex("e0008052")                         # mov w0, #0x17 → #7
MASK14 = bytes.fromhex("ca10a072"), bytes.fromhex("4a00a072")                       # movk w10, #0x86, lsl #16 → #2
MASK15_W0 = bytes.fromhex("8042a072"), bytes.fromhex("8000a072")                    # movk w0, #0x214, lsl #16 → #4
MASK15_W8 = bytes.fromhex("8842a072"), bytes.fromhex("8800a072")                    # movk w8, …
UNSUPPORTED, PROVIDER, CAPABILITY = (struct.pack("<i", x) for x in (0x10, 0xb4, 0x2dc))


def _ios14(kind, table1, mask, table2, group):
    """group = 表 2 里枚举 0x3b 的那一组（表 1 里 J96 那组三份都是 0x1c）。"""
    return ((kind, *TYPE, 0), (table1, b"\0", b"\x1c", 1), (mask, *MASK14, 0), (table2, b"\0", bytes([group]), 1))


def _ios15(kind, table1, mask, words, table2):
    return ((kind, *TYPE, 0), (table1, UNSUPPORTED, PROVIDER, 4), (mask, *words, 0), (table2, UNSUPPORTED, CAPABILITY, 4))


# (位置, 原字节, 新字节, 表项大小；0 = 不随机型挪)，表的位置是 J72 那一项。locationd 是文件偏移，其余是共享缓存地址
PLATFORM = {
    "ios14": {
        "locationd": _ios14(0x300eec, 0xfdcbbf + J72, 0x301524, 0xfdcc71 + J72, 0xa3),
        "CoreLocation": _ios14(0x185f77140, 0x185fa814e + J72, 0x185f77748, 0x185fa8200 + J72, 0xa7),
        "CoreMotion": _ios14(0x18ac3146c, 0x18ad43a86 + J72, 0x18ac31a74, 0x18ad43b38 + J72, 0xa7),
    },
    "ios15": {
        "locationd": _ios15(0x363744, 0x363944, 0x3640b0, MASK15_W0, 0x364260),
        "CoreLocation": _ios15(0x187328118, 0x18737cc58, 0x18737d37c, MASK15_W8, 0x18737d560),
        "CoreMotion": _ios15(0x18cc4b3a8, 0x18cd8286c, 0x18cc52ce4, MASK15_W8, 0x18cd82cec),
    },
}


def platform_edits(ctx, *images):
    index = hw(ctx)["cl_platform"] - J72
    return [(at + index * size, before, after) for image in images
            for at, before, after, size in PLATFORM.get(ctx.t["version"], {}).get(image, ())]


def reply_edits(version):
    (host, end), hooks = REPLIES[version]
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(Path(__file__).with_name("motion_replies.S"), Path(work) / "motion.o",
                                 {"HOST": hex(host), version.upper(): None})
    if len(code) > end - host:
        raise ValueError("motion_replies.S 超出可用空间")
    return [(host, bytes(len(code)), bytes(code)), *((offset, old, isa.b(offset, host + symbols[name])) for offset, old, name in hooks)]


class Motion(SourceOverlay):
    id = "rootfs.motion"
    versions = tuple(REPLIES)
    note = "locationd 的本机机型与 M7 旧格式包"
    items = (SourceItem(source="patch:locationd", dest=SOURCE, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        version, output = ctx.t["version"], Path(ctx.wk("motion")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        edits = [*platform_edits(ctx, name), *reply_edits(version), *((POWER,) if version == "ios13" else ())]
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / SOURCE).read_bytes(), edits, name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def cache_edits(self, ctx, cache):
        return platform_edits(ctx, "CoreLocation", "CoreMotion")
