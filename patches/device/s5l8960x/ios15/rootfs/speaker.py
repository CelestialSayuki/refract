"""扬声器保护：15 的 VirtualAudio 不认 mini 2，扬声器没有任何保护和音效处理，音量 100% 时功放开到 +12 dB。

VirtualAudio 按机型编号查声音通路。J85 是 42，名字 j85 还在，通路设置删了：日志写 Unknown product ID (42)，扬声器的
DSP chain 是 'none'，原机的 Library/Audio/Tunings/J85 没人读。J71（35）、J72（38）还在，不用改。

12.5.8 里 J85 有自己的一份设置，处理程序和 J71 共用；和 15 的 J71 那份逐项比，音量表只差两项。
两者的扬声器保护都是 spp2，声音文件的结构也一样。所以把 J85 接到 J71 的设置上，名字仍用 j85（读本机的文件），那两项改回 12 的值：
  +0x50 原来没设 → -58 dB；+0xb4 -18 dB → -26 dB（相对音量表开头 +0x80）。
改后日志里有 spp2 和 j85_speaker_general；功放固定 0 dB，音量在保护之前用软件调。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import hw
from patches.lib.userland import macho_patch

VIRTUAL_AUDIO = "Library/Audio/Plug-Ins/HAL/VirtualAudio.plugin/VirtualAudio"
J71 = 35
# 各跳转表：{表的文件偏移: (不认识的机型, J71)}，一格两字节，从编号 6 开始
TABLES = {
    0x4c29ca: (0x03fa, 0x00a8),         # 通路设置
    0x4c279a: (0x03c2, 0x031f),         # 通路处理程序
    0x4c3058: (0x016f, 0x0071),         # 麦克风
}
MIC_ORDER = (0x4250ec, 0x529c0da9)         # mov w9, #0xe06d：麦克风顺序按哪种排，第 n 位是编号 35 + n


def edits(product):
    """让编号 product 走 J71 的设置。"""
    slots = [(table + 2 * (product - 6), before.to_bytes(2, "little"), after.to_bytes(2, "little")) for table, (before, after) in TABLES.items()]
    site, order = MIC_ORDER
    return [
        *slots,
        (site, order, order | 1 << (product - J71) + 5),
        (0x466f4c, 0x52800001 | J71 << 5, 0x52800001 | product << 5),       # mov w1, #编号：声音文件用的名字
        # 从空的默认值复制 → strb w8, [x19, #0xd0]; mov w10, #-58.0; str w10, [x19, #0xd4]; nop（w8 是 1）
        (0x466e14, "2a0140396a420339200540bd60d600bd", "684203390a4db8526ad600b91f2003d5"),
        (0x466e28, 0x52b83209, 0x52b83a09),                                 # mov w9, #-18.0 → #-26.0
    ]


class Speaker(SourceOverlay):
    id = "rootfs.speaker"
    note = "扬声器用原机的保护和音效参数（15 没有 mini 2 的设置，不改会没有保护、功放开到 +12 dB）"
    items = (SourceItem(source="patch:VirtualAudio", dest=VIRTUAL_AUDIO, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def items_for(self, ctx):
        return self.items if hw(ctx).get("audio_product") else ()

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("speaker")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / VIRTUAL_AUDIO).read_bytes(), edits(hw(ctx)["audio_product"]), name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)
