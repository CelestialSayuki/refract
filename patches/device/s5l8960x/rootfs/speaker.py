"""扬声器保护：15、16 的 VirtualAudio 不认 mini 2，扬声器没有任何保护和音效处理，音量 100% 时功放开到 +12 dB。

VirtualAudio 按机型编号查声音通路。J85 的名字 j85 还在，设置删了：日志写 Unknown product ID，扬声器的 DSP chain 是 'none'，
原机的 Library/Audio/Tunings/J85 没人读。J71、J72 还在（共用一份），13、14 三台都在，不用改。编号每版不同，写在机型的 audio_product。

12.5.8 里 J85 有自己的一份设置，处理程序和 J71 共用；和新系统的 J71 那份逐项比，音量表只差两项。两者的扬声器保护都是 spp2，
声音文件的结构也一样。所以把 J85 接到 J71 的设置上，名字仍用 j85（读本机的文件），那两项改回 12 的值：
  +0x50 原来没设 → -58 dB；+0xb4 -18 dB → -26 dB（相对音量表开头 +0x80）。
编解码器防风噪和 TTY 两个开关 12 里也有，一起补上。改后日志里有 spp2 和 j85_speaker_general；功放固定 0 dB，音量在保护之前用软件调。
"""
from pathlib import Path
from typing import NamedTuple

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import hw
from patches.lib.userland import macho_patch

VIRTUAL_AUDIO = "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"


class Release(NamedTuple):
    """VirtualAudio 各版不同的地方，位置都是文件偏移。"""
    system: str
    j71: int                    # J71 的编号
    tables: tuple               # 跳转表：(表, 第一项的编号, 一格几字节, 不认识的机型那格, J71 那格)
    bitmaps: tuple              # 机型位图：(指令, 原指令, 立即数第 0 位的编号)
    name: int                   # mov w1, #编号：声音文件用的名字
    volume: tuple               # 音量表两项：(+0x50, +0xb4)


def edits(release, product):
    """让编号 product 走 J71 的设置。"""
    offset, limit = release.volume
    return [
        *((table + size * (product - first), before.to_bytes(size, "little"), after.to_bytes(size, "little"))
          for table, first, size, before, after in release.tables),
        *((site, word, word | 1 << product - first + 5) for site, word, first in release.bitmaps),
        (release.name, 0x52800001 | release.j71 << 5, 0x52800001 | product << 5),
        # 从空的默认值复制 → strb w8, [x19, #0xd0]; mov w10, #-58.0; str w10, [x19, #0xd4]; nop（w8 是 1）
        (offset, "2a0140396a420339200540bd60d600bd", "684203390a4db8526ad600b91f2003d5"),
        (limit, 0x52b83209, 0x52b83a09),                                    # mov w9, #-18.0 → #-26.0
    ]


class Speaker(SourceOverlay):
    note = "扬声器用原机的保护和音效参数（新系统没有 mini 2 的设置，不改会没有保护、功放开到 +12 dB）"
    release = None              # 各系统填
    items = (SourceItem(source="patch:VirtualAudio", dest=VIRTUAL_AUDIO, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def _product(self, ctx):
        return hw(ctx).get("audio_product", {}).get(self.release.system)

    def items_for(self, ctx):
        return self.items if self._product(ctx) else ()

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("speaker")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / VIRTUAL_AUDIO).read_bytes(), edits(self.release, self._product(ctx)), name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)
