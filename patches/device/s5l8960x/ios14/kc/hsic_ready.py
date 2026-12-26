"""Mav7 装完固件重启期间不提前拉高 HOST_READY。原因和改法见 ios13/kc/hsic_ready.py。

14/15 用系统自带的 AppleUSBHSICPort，setProperties 的代码与 13 相同，但虚表槽和 DEVICE_READY 的字段偏移各不相同；
后者弄错了照样能改成功，所以同时核对中断处理函数里写这个字段的指令。
"""
import struct

from core.patch import Patch
from patches.device.s5l8960x.ios13.kc.hsic_ready import DONE, LOAD, MOV0, MOV1, RET0, START
from patches.lib.epitaxy import isa

READ_LINE = (0xB85CC3A8, 0x7100011F, 0x1A9F07E8)        # deviceReadyInterrupt：ldur w8,[x29,#-0x34]; cmp w8,#0; cset w8,ne


class KcHsicReady(Patch):
    id = "kc.hsic_ready"
    layer = "kc"
    feature = "baseband"
    scope = "version"
    requires = ()
    after = ("kc.a7_kexts",)
    note = "DEVICE_READY 之前不拉高 HOST_READY（Mav7 HSIC）"
    slot = 0x790                # setProperties 调用的虚表槽
    device_ready = 0x418        # DEVICE_READY 的当前值

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        load = (LOAD[0], 0xF9400103 | self.slot >> 3 << 10, LOAD[2])            # ldr x3,[x8,#slot]
        stop = struct.pack("<5I", *load, MOV0, isa.b(0x10, 0x40))
        ready = struct.pack("<4I", *READ_LINE, 0x39000268 | self.device_ready << 10)     # strb w8,[x19,#device_ready]
        at = data.find(stop)
        if (data.count(stop) != 1 or data.count(ready) != 1
                or data[at + START:at + START + 16] != struct.pack("<4I", *load, MOV1)
                or struct.unpack_from("<I", data, at + DONE)[0] != RET0):
            raise ValueError("AppleUSBHSICPort 与预期不符")
        struct.pack_into("<4I", data, at, MOV0, *load)
        start = at + START
        struct.pack_into("<4I", data, start,
                         0x39400268 | self.device_ready << 10,                  # ldrb w8,[x19,#device_ready]
                         0x34000008 | (at + DONE - start - 4 >> 2) << 5,        # cbz w8,<返回成功>
                         MOV1, isa.b(start + 12, at + 4))
        out = ctx.wk("kc.hsic-ready.raw")
        open(out, "wb").write(data)
        return out
