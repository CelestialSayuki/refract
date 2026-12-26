"""Mav7 装完固件重启期间不提前拉高 HOST_READY。

HSIC 握手由调制解调器先给 DEVICE_READY，端口收到中断才上电、拉高 HOST_READY（12.5.8 串口实测就是这个次序，
随后 110 ms 枚举成功）。13 的 CommCenter 在它还没起来时就给端口写 StartDevice 属性，端口照做，它起来后便不再上 HSIC。
AppleUSBHSICPort::setProperties 的 StartDevice 改为：DEVICE_READY 还是 0 就直接返回成功，等中断那条路上电。
Wi-Fi 口由主机先拉高，但 Wi-Fi 驱动直接调内核接口，不经过 setProperties。
"""
import struct

from core.patch import Patch
from patches.lib.epitaxy import isa

DEVICE_READY = 0x428            # AppleUSBHSICPort 里 DEVICE_READY 的当前值，中断处理时更新
LOAD = (0xF9400268, 0xF943C503, 0xAA1303E0)      # ldr x8,[x19]; ldr x3,[x8,#0x788]; mov x0,x19
MOV0, MOV1, RET0 = 0x52800001, 0x52800021, 0x52800014      # mov w1,#0; mov w1,#1; mov w20,#0
START, DONE = 0x30, 0x220       # 相对 StopDevice 分支：StartDevice 分支、"返回成功"


class KcHsicReady(Patch):
    id = "kc.hsic_ready"
    layer = "kc"
    feature = "baseband"
    scope = "version"
    requires = ()
    note = "DEVICE_READY 之前不拉高 HOST_READY（Mav7 HSIC）"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        stop = struct.pack("<5I", *LOAD, MOV0, isa.b(0x10, 0x40))       # 末条跳到两个分支共用的尾部
        at = data.find(stop)
        if (at < 0 or data.find(stop, at + 1) >= 0
                or data[at + START:at + START + 16] != struct.pack("<4I", *LOAD, MOV1)
                or struct.unpack_from("<I", data, at + DONE)[0] != RET0):
            raise ValueError("AppleUSBHSICPort::setProperties 与预期不符")
        # Stop 分支把 mov w1,#0 提到最前，Start 分支就能借用它后面的三条，腾出位置放判断
        struct.pack_into("<4I", data, at, MOV0, *LOAD)
        start = at + START
        struct.pack_into("<4I", data, start,
                         0x39400268 | DEVICE_READY << 10,                       # ldrb w8,[x19,#DEVICE_READY]
                         0x34000008 | (at + DONE - start - 4 >> 2) << 5,        # cbz w8,<返回成功>
                         MOV1, isa.b(start + 12, at + 4))
        out = ctx.wk("kc.hsic-ready.raw")
        open(out, "wb").write(data)
        return out
