"""15.8.8 的 VirtualAudio 改哪里，做法和原因见 device/s5l8960x/rootfs/speaker.py。"""
from patches.device.s5l8960x.rootfs import speaker


class Speaker(speaker.Speaker):
    id = "rootfs.speaker"
    release = speaker.Release(
        system="ios15",
        j71=35,
        tables=((0x4c29ca, 6, 2, 0x3fa, 0xa8),              # 通路设置
                (0x4c279a, 6, 2, 0x3c2, 0x31f),             # 通路处理程序
                (0x4c3058, 6, 2, 0x16f, 0x71),              # 麦克风
                (0x4c26c9, 0, 1, 1, 0)),                    # TTY
        bitmaps=((0x4250ec, 0x529c0da9, 35),                # mov w9, #0xe06d：麦克风顺序
                 (0x133534, 0xd29f81a9, 38)),               # mov x9, #0xfc0d：编解码器防风噪
        name=0x466f4c,
        volume=(0x466e14, 0x466e28),
    )
