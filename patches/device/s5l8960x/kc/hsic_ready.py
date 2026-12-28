"""Mav7 装完固件重启期间不提前拉高 HOST_READY。

HSIC 握手由调制解调器先给 DEVICE_READY，端口收到中断才上电、拉高 HOST_READY（12.5.8 串口实测就是这个次序，
随后 110 ms 枚举成功）。13 的 CommCenter 在它还没起来时就给端口写 StartDevice 属性，端口照做，它起来后便不再上 HSIC。
AppleUSBHSICPort::setProperties 的 StartDevice 改为：DEVICE_READY 还是 0 就直接返回成功，等中断那条路上电。
Wi-Fi 口由主机先拉高，但 Wi-Fi 驱动直接调内核接口，不经过 setProperties。

14 起用系统自带的 AppleUSBHSICPort，setProperties 的代码与 13 相同，但虚表槽和 DEVICE_READY 的字段偏移各不相同；
后者弄错了照样能改成功，所以同时核对中断处理函数里写这个字段的指令。
"""
import struct

from core.patch import Patch
from patches.lib.epitaxy import isa

# 版本: (setProperties 调用的虚表槽, DEVICE_READY 的当前值，中断处理时更新)
FIELDS = {"ios13": (0x788, 0x428), "ios14": (0x790, 0x418), "ios15": (0x788, 0x420)}
READ_LINE = (0xB85CC3A8, 0x7100011F, 0x1A9F07E8)          # deviceReadyInterrupt：ldur w8,[x29,#-0x34]; cmp w8,#0; cset w8,ne
MOV0, MOV1, RET0 = 0x52800001, 0x52800021, 0x52800014      # mov w1,#0; mov w1,#1; mov w20,#0
START, DONE = 0x30, 0x220       # 相对 StopDevice 分支：StartDevice 分支、"返回成功"


class KcHsicReady(Patch):
    id = "kc.hsic_ready"
    layer = "kc"
    feature = "baseband"
    versions = tuple(FIELDS)
    after = ("kc.native_drivers",)
    note = "DEVICE_READY 之前不拉高 HOST_READY（Mav7 HSIC）"

    def apply(self, ctx, art):
        data, version = bytearray(open(art, "rb").read()), ctx.t["version"]
        slot, device_ready = FIELDS[version]
        load = (0xF9400268, 0xF9400103 | slot >> 3 << 10, 0xAA1303E0)      # ldr x8,[x19]; ldr x3,[x8,#slot]; mov x0,x19
        stop = struct.pack("<5I", *load, MOV0, isa.b(0x10, 0x40))          # 末条跳到两个分支共用的尾部
        ready = struct.pack("<4I", *READ_LINE, 0x39000268 | device_ready << 10)       # strb w8,[x19,#device_ready]
        at = data.find(stop)
        if (data.count(stop) != 1 or version != "ios13" and data.count(ready) != 1
                or data[at + START:at + START + 16] != struct.pack("<4I", *load, MOV1)
                or struct.unpack_from("<I", data, at + DONE)[0] != RET0):
            raise ValueError("AppleUSBHSICPort 与预期不符")
        # Stop 分支把 mov w1,#0 提到最前，Start 分支就能借用它后面的三条，腾出位置放判断
        struct.pack_into("<4I", data, at, MOV0, *load)
        start = at + START
        struct.pack_into("<4I", data, start,
                         0x39400268 | device_ready << 10,                       # ldrb w8,[x19,#device_ready]
                         0x34000008 | (at + DONE - start - 4 >> 2) << 5,        # cbz w8,<返回成功>
                         MOV1, isa.b(start + 12, at + 4))
        out = ctx.wk("kc.hsic-ready.raw")
        open(out, "wb").write(data)
        return out
