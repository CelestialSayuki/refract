"""locationd 按旧格式和 M7 通信。

13 不带 M7（Oscar1）固件，J72 用的是 12.5.8 那份。13 改了几种包的长度，长度不符的一方会整包丢掉：
  命令 4 供电状态  2 → 4         13 在“接着电源”后面多发“充满”和充电器类别；按 12 只发前 2 字节
  命令 6 配置      0x2f → 0x2e   去掉了 captureMode；M7 不收短包，动作识别和计步从没开过
  回包 3 运动状态  0x5d → 0x67
  回包 4 计步状态  0x3d → 0x41
回包 0x20（0xbd → 0xb5）、0x29（0x31 → 0x45）长度也不同，没有转换（用途没查清）。
发出的配置补回 captureMode，收到的旧包补成新布局（新增字段填 0）再走原来的处理函数。
实现在 motion_replies.S，放在 Mach-O 头后的空隙里。
"""
import tempfile
from pathlib import Path

from core.assembly import assemble
from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

SOURCE = "usr/libexec/locationd"
HOST, HOST_END = 0x3000, 0x31c0                                             # 加载命令之后、__text 之前
HOOKS = ((0x9fa3d0, 0x71019c5f, "motion_state"), (0x9fa3e4, 0x7101045f, "pedometer_state"),    # cmp w2, #0x67 / #0x41
         (0x9f1578, 0x528005c2, "configure"))                                                 # mov w2, #0x2e
POWER = (0x8498ec, 0x52800082, 0x52800042)                                  # 命令 4：mov w2, #4 → #2


def edits(host, end, hooks, **defines):
    """转接代码放在 host，hooks 逐处跳进去；返回 [(文件偏移, 原字节, 新内容)]。"""
    with tempfile.TemporaryDirectory() as work:
        code, symbols = assemble(Path(__file__).with_name("motion_replies.S"), Path(work) / "motion.o", {"HOST": hex(host), **defines})
    if len(code) > end - host:
        raise ValueError("motion_replies.S 超出可用空间")
    return [(host, bytes(len(code)), bytes(code)),
            *((offset, old, isa.b(offset, host + symbols[name])) for offset, old, name in hooks)]


def build(ctx, sites):
    output = Path(ctx.wk("motion-replies")) / "locationd"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(macho_patch.edit((Path(ctx.mount_rootfs("j96")) / SOURCE).read_bytes(), sites, "locationd"))
    macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
    return str(output)


def build_locationd(ctx):
    return build(ctx, [*edits(HOST, HOST_END, HOOKS), POWER])


class MotionReplies(SourceOverlay):
    id = "rootfs.motion_replies"
    feature = "core"
    note = "locationd 接受 M7 旧格式的运动、计步状态包"
    items = (SourceItem(source="patch:motion-replies", dest=SOURCE, op="patch", depends_on_signing=True,
                        mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_locationd(ctx)
