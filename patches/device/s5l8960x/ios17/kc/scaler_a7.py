"""17 的硬件缩放驱动不认 A7（设备树里 hardware-version 是 1，它从 2 起），缩略图、视频缩放都要靠它。

A7 用的类都还在，只是没人选。补三处：选类、组件配置、能力表。
新代码不能指向驱动的只读数据：搬驱动时那一段会挪位。
组件配置同 16 的 A7，颜色矩阵用 A8 的版本（原因见 kc/scaler_colors.py）；能力表按 16、17 共有的各行逐字节对应得出。
"""
import struct

from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep

HAL, SCALING = 0xfffffff007ab9368, 0xfffffff007ab9660           # AppleM2ScalerCSCHalMSR、M2ScalerScalingControlMSR 的元类
TABLE, ROW = 0xfffffff005abfa58, 0x240                          # 能力表，第一行是 A8
SPARE = (31, 32)                                                # 最后两行是新机型的，换成 A7 的两个步进
STEPPINGS = ((0x10001, 0), (0x10002, 1))                        # (硬件版本, 第 293 字节)
NOP = 0xd503201f


class ScalerA7(KernelStep):
    id = "kc.scaler_a7"
    versions = ("ios17",)
    after = ("kc.strip", "kc.lse_emul")
    note = "硬件缩放驱动认回 A7"

    def edit(self, ctx, ed):
        base = allocate_prelink(ed.kernel, 0x78)
        config = base + 0x2c
        ed.place(base, struct.pack("<11I",
                                   0x51000b08,                              # sub w8, w24, #2
                                   0x7100071f,                              # cmp w24, #1
                                   0x54000040,                              # b.eq +8
                                   isa.b(base + 12, 0xfffffff0068fd4bc),
                                   0xaa0303f4, 0xaa0203f5, 0xaa0103f6, 0xaa0003f7,      # 原来的 mov x20～x23
                                   isa.adrp(base + 32, HAL, 0), isa.add_lo12(HAL, 0),
                                   isa.b(base + 40, 0xfffffff0068fd524)))
        ed.place(config, struct.pack("<19I",
                                     0x5100094b,                            # sub w11, w10, #2
                                     0x7100055f,                            # cmp w10, #1
                                     0x54000040,                            # b.eq +8
                                     isa.b(config + 12, 0xfffffff0068fd8ac),
                                     0xaa0003f3,                            # mov x19, x0
                                     0x4f000440, 0x3c80c260,                # {2, 2, 2, 2}
                                     0xd2800069, 0xf2c00049, 0xf801c269, 0xf802427f,    # {3, 2, 0, 0}
                                     0xd2c00049, 0xf802c269, 0xfc034260,                # {0, 2, 2, 2}
                                     0xf900227f, 0xb9003e7f,
                                     isa.adrp(config + 64, SCALING, 0), isa.add_lo12(SCALING, 0),
                                     isa.b(config + 72, 0xfffffff0068fdbd8)))
        ed.write(0xfffffff0068fd4b8, 0x51000b08, isa.b(0xfffffff0068fd4b8, base))
        ed.write(0xfffffff0068fd8a8, 0x5100094b, isa.b(0xfffffff0068fd8a8, config))
        for address, before, after in ((0xfffffff0068fd768, 0x51000908, 0x71000908),    # 电源管理各代同一个类，A7 取第一项
                                       (0xfffffff0068fd76c, 0x7100511f, 0x1a8833e8),    # csel w8, wzr, w8, lo
                                       (0xfffffff0068fd770, 0x540000a2, NOP)):
            ed.write(address, before, after)
        a8 = ed.kernel.read(TABLE, ROW)
        for index, (hardware, flag) in zip(SPARE, STEPPINGS):
            row = bytearray(a8)
            struct.pack_into("<2I", row, 0, 1, hardware)
            for at in (23, 24, 140, 144, 292):
                row[at] = 0
            row[293] = flag
            ed.write(TABLE + index * ROW, ed.kernel.read(TABLE + index * ROW, ROW), bytes(row))
