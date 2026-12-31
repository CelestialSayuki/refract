"""“声音”设置里的设备名：iOS 驱动直接用芯片型号（CS35L19、CS42L81），换成人看得懂的；两条通话线路照 macOS 12 的做法隐藏。

设备 UID（Speaker、Codec）不变，脚本按 UID 找设备。
"""
import struct

from patches.lib.epitaxy.isa import address, address_target
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel, write_output
from patches.system.macos12.kc.audio_private import AudioPrivate

AMP = "com.apple.driver.AppleCS35L19Amp"
CODEC = "com.apple.driver.AppleCS42L81Audio"
# 功放驱动的三个名字连着放；这里只会用到第一个，后两个的位置让给新名字
CHIPS = b"\0CS35L19\0CS35L21\0CS35Lxx unknown\0"
SPEAKERS = b"iPad Speakers\0"
# 耳机口和内置麦克风在同一个设备里，输入、输出两张表都会出现这个名字
JACK = b"iPad Microphone & Headphones\0"
RET = 0xd65f03c0


def rename_chip(data, start, end):
    """在 [start, end) 里把功放型号名换成 SPEAKERS，长度不变。"""
    at = data.find(CHIPS, start, end)
    if at < 0 or data.find(CHIPS, at + 1, end) >= 0:
        raise ValueError("功放型号名不是恰好一处")
    data[at + 1:at + len(CHIPS)] = SPEAKERS.ljust(len(CHIPS) - 1, b"\0")


def name_getter(words, vm, name):
    """返回 name 的小函数（adrp x0; add x0,x0; ret）的下标，必须唯一。"""
    found = [i for i in range(len(words) - 2) if words[i + 2] == RET and words[i] & 0x9f00001f == 0x90000000
             and words[i + 1] & 0xffc003ff == 0x91000000 and address_target(words[i], words[i + 1], vm + 4 * i) == name]
    if len(found) != 1:
        raise ValueError(f"返回耳机口型号名的函数有 {len(found)} 个，应为 1")
    return found[0]


class AudioNames(AudioPrivate):
    id = "kc.audio_names"
    after = ("kc.bluetooth",)
    note = "“声音”设置：隐藏两条通话线路，扬声器、麦克风和耳机口不再显示芯片型号"

    def apply(self, ctx, art):
        kernel = Kernel(super().apply(ctx, art))
        data = bytearray(kernel.data)

        info = kernel.kexts[AMP]
        size = info["_PrelinkExecutableSize"]
        start = kernel.offset(info["_PrelinkExecutableLoadAddr"], size)
        rename_chip(data, start, start + size)

        info = kernel.kexts[CODEC]
        size, base = info["_PrelinkExecutableSize"], info["_PrelinkExecutableLoadAddr"]
        start = kernel.offset(base, size)
        at = kernel.data.find(b"\0CS42L81\0", start, start + size)
        if at < 0:
            raise ValueError("找不到耳机口型号名")
        text = next(s for s in kernel.ksegments(CODEC) if s["name"] == "__TEXT_EXEC")
        code = kernel.offset(text["vm"], text["fs"])
        words = struct.unpack_from(f"<{text['fs'] // 4}I", data, code)
        i = name_getter(words, text["vm"], base + at + 1 - start)
        cave = allocate_prelink(kernel, len(JACK))
        off = kernel.offset(cave, len(JACK))
        data[off:off + len(JACK)] = JACK
        data[code + 4 * i:code + 4 * i + 8] = address(text["vm"] + 4 * i, cave, 0)
        return write_output(ctx.wk("audio_names"), "kc.audio-names.raw", data)
