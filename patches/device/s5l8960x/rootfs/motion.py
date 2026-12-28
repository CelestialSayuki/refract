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
import tempfile
from pathlib import Path

from core.assembly import assemble
from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.model import hw
from patches.lib.userland import macho_patch

SOURCE = "usr/libexec/locationd"
J72 = 0x26


def reply_edits(version, room, hooks):
    host, end = room
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(Path(__file__).with_name("motion_replies.S"), Path(work) / "motion.o",
                                 {"HOST": hex(host), version.upper(): None})
    if len(code) > end - host:
        raise ValueError("motion_replies.S 超出可用空间")
    return [(host, bytes(len(code)), bytes(code)), *((offset, old, isa.b(offset, host + symbols[name])) for offset, old, name in hooks)]


class Motion(SourceOverlay):
    note = "locationd 的本机机型与 M7 旧格式包"
    # 各系统填
    room = ()                   # 转接代码放在 locationd 的 (开头, 末尾)
    hooks = ()                  # 三处跳转：(文件偏移, 原指令, motion_replies.S 的入口)
    edits = ()                  # locationd 的其余改动：(文件偏移, 原字节, 新字节)
    # {"locationd"、"CoreLocation"、"CoreMotion": ((位置, 原字节, 新字节, 表项大小；0 = 不随机型挪), …)}；
    # locationd 是文件偏移，其余是共享缓存地址，表的位置是 J72 那一项
    platform = {}
    items = (SourceItem(source="patch:locationd", dest=SOURCE, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def _platform(self, ctx, *images):
        index = hw(ctx)["cl_platform"] - J72
        return [(at + index * size, before, after) for image in images for at, before, after, size in self.platform.get(image, ())]

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("motion")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        edits = [*self._platform(ctx, name), *reply_edits(ctx.t["version"], self.room, self.hooks), *self.edits]
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / SOURCE).read_bytes(), edits, name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def cache_edits(self, ctx, cache):
        return self._platform(ctx, "CoreLocation", "CoreMotion")
