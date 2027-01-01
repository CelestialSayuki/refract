"""AppleARMPMU 采样判空，原因见 system/ios16/kc/pmu_null.py。取到的样本对象为空时释放数组 x24，走原函数释放结果数组、返回 NULL 的出口。"""
import struct

from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep

SITE, OLD, EMPTY = 0xfffffff005ebc6cc, 0xaa0003f7, 0xfffffff005ebc798     # mov x23, x0


class PmuNull(KernelStep):
    id = "kc.pmu_null"
    after = ("kc.strip", "kc.lse_emul")
    note = "AppleARMPMU 采样判空"

    def edit(self, ctx, ed):
        base = allocate_prelink(ed.kernel, 0x24)
        ed.place(base, struct.pack("<9I",
                                   0xb4000060,                  # cbz x0, +12
                                   OLD,
                                   isa.b(base + 8, SITE + 4),
                                   0xf9400308,                  # ldr x8, [x24]
                                   0xf9401508,                  # ldr x8, [x8, #0x28]
                                   0xaa1803e0,                  # mov x0, x24
                                   0xd63f0100,                  # blr x8
                                   0xf9400268,                  # ldr x8, [x19]
                                   isa.b(base + 32, EMPTY)))
        ed.write(SITE, OLD, isa.b(SITE, base))
