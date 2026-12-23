"""喇叭功放的增益：出厂 0x16 -> 0x10（低 6 dB）。

内核驱动 AppleMAX98721Amp 不复制配置，直接拿设备树 speaker-config 的数据当配置表（每颗功放 0x10 字节），每次上电
按表写寄存器，第 1 字节低 5 位写 0x2D（增益，1 dB 一档）；驱动自己只读这张表。iOS 靠用户态的 EQ、限幅和振膜/温度保护
才敢用 0x16，macOS 没有这套保护。在设备树里改，功放第一次上电就是这个值；内核代码不再碰增益，这里是唯一的限制，
所以数据和 J81 出厂值不符时报错停下，不能放行。

增益不随音量变：系统音量由 MacAudio.driver 在数字信号上做（rootfs.speaker_dsp，另降 3 dB 并带 200 Hz 高通）。
第 0 字节（0x2C，滤波）不动：它的含义只在同系列芯片的 Linux 驱动里见过，没在 J81 上核对。
"""
from pathlib import Path

from core.patch import Patch

GAIN = 0x10
AMPS = 2
STOCK = bytes.fromhex("d116002a00840003010050ffffffffff")
SAFE = STOCK[:1] + bytes([GAIN]) + STOCK[2:]
# 扁平设备树的属性：名字 32 字节（补零）、长度 4 字节、数据
HEADER = b"speaker-config".ljust(32, b"\0") + (len(STOCK) * AMPS).to_bytes(4, "little")


def patch_tree(data):
    if data.count(HEADER) != 1:
        raise ValueError("DeviceTree 里 speaker-config 不是恰好一处（或长度不符）")
    at = data.index(HEADER) + len(HEADER)
    end = at + len(STOCK) * AMPS
    if data[at:end] == SAFE * AMPS:
        return data
    if data[at:end] != STOCK * AMPS:
        raise ValueError(f"speaker-config 不是 J81 出厂值：{data[at:end].hex()}")
    return data[:at] + SAFE * AMPS + data[end:]


class SpeakerSafety(Patch):
    id = "dt.speaker_safety"
    layer = "dt"
    role = "transform"
    feature = "macos"
    requires = ("dt.soc_identity",)
    note = "喇叭功放增益 0x16 -> 0x10（macOS 没有扬声器保护）"

    @property
    def checkpoint_version(self):
        """改后的配置，值变了就不同。"""
        return SAFE.hex()

    def apply(self, ctx, art):
        output = Path(ctx.wk("DeviceTree.speaker.raw"))
        output.write_bytes(patch_tree(Path(art).read_bytes()))
        return str(output)
