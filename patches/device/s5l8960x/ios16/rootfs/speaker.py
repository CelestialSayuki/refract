"""16.7.16 的 VirtualAudio 改哪里，做法和原因见 device/s5l8960x/rootfs/speaker.py。

声音文件用到的 20 种音频处理（spp2 等）16 的 libAudioDSP 都还有。
"""
from patches.device.s5l8960x.rootfs import speaker


class Speaker(speaker.Speaker):
    id = "rootfs.speaker"
    release = speaker.Release(
        system="ios16",
        j71=43,
        tables=((0x498f62, 6, 2, 0x835, 0x592),             # 通路设置
                (0x498bf8, 6, 2, 0x44e, 0x270),             # 通路处理程序
                (0x49965a, 6, 1, 109, 30),                  # 麦克风
                (0x498b11, 0, 1, 1, 0)),                    # TTY
        bitmaps=((0x3f7f8c, 0x529005a9, 43),                # mov w9, #0x802d：麦克风顺序
                 (0xf76b4, 0xf2e7802a, 48)),                # movk x10, #0x3c01, lsl #48：编解码器防风噪
        name=0x435da0,
        volume=(0x435d04, 0x435d18),
    )
