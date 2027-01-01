"""iPad 5 的 AppleD2365PMU 原位改成 N66 的 D2255：供电轨、GPIO、中断、校准寄存器换成原机 15.8.8 驱动里的值。

保留 16 的类、虚表、对象布局和 RTC，只改立即数和两张表。两份驱动的指令一一对应，只取立即数；偏移都相对各自的 __text / __const。
另外把 TriStar 电流读数（通道 0x17）的换算系数换成原机的。
"""
from hashlib import sha256
import struct

from core import firmware
from patches.lib.kernel.image import Kernel
from patches.lib.kernel.step import KernelStep

HOST, NATIVE = "com.apple.driver.AppleD2365PMU", "com.apple.driver.AppleD2255PMU"
DIGESTS = {             # __text、__const
    "stock": ("12956721c5ec46f2c84fecdee337debb9a6d61f608359ca8fcf800118e022561",
              "9d8ece483a4a4ad3ed685038547c15c323cf7dd6f17285a2f8d70e5a94056555"),
    "native": ("b358127c2147513de9186cd6a2ded8f235a75dd9acbf4dce4476c34078995d79",
               "30c5bdca744832f5804f1b5b0c4f6b63738bdd8967817759b392baeec8bc245a"),
}
EVENT_BYTES = 25
TABLES = (              # __const 里：(D2365 的位置, D2255 的位置, 字节数)
    (0x72, 0x2ae, 29 * 12),                         # 供电轨：电压范围、步进、掩码、寄存器
    (0x54, 0x294, EVENT_BYTES),                     # 唤醒掩码
    (0x43c + 4 * 4, 0x1b0 + 4 * 4, 4),              # 电流换算表里 TriStar 那一项（通道 0x17 − 0x13）
)

# 指令对（iPad 5 的位置, 原机的位置）：事件读写、逐字节循环、每次两字节的初始化上界和同一中断向量的四个引用。
EVENTS = (
    (0x03a0, 0x0eb4), (0x03f0, 0x0f04), (0x040c, 0x0f20), (0x0a88, 0x159c),
    (0x0b28, 0x163c), (0x0cf0, 0x1804), (0x132c, 0x1e34), (0x1374, 0x1e7c),
    (0x1b24, 0x268c), (0x1dac, 0x2a30), (0x1dc8, 0x2a4c), (0x2498, 0x28fc),
    (0x2594, 0x2f58), (0x25bc, 0x2f80), (0x25d4, 0x2f98), (0x3af8, 0x4514),
    (0x3bd8, 0x45f4), (0x4724, 0x512c),
    (0x0420, 0x0f34), (0x0430, 0x0f44), (0x0438, 0x0f4c), (0x0454, 0x0f68),
)
COPIES = (
    (0x3aa0, 0x44bc), (0x3aa4, 0x44c0), (0x3b88, 0x45a4), (0x3b8c, 0x45a8),
    (0x1a64, 0x2558), (0x1b3c, 0x26a4),
)
# 初始化直接读写 0x964，另外 21 个 GPIO 中前 17 个连续排列，最后 4 个按六字节寻址。
GPIO = (
    (0x06b8, 0x11dc), (0x06e0, 0x1204),
    (0x0694, 0x11b8), (0x0d08, 0x181c), (0x0d3c, 0x1850), (0x0d58, 0x186c),
    (0x0d6c, 0x1880), (0x1b8c, 0x26f4), (0x1d98, 0x2a1c), (0x24cc, 0x2924),
    (0x254c, 0x2f3c), (0x25e8, 0x2fac), (0x2a20, 0x340c), (0x2a2c, 0x3418),
    (0x2a64, 0x3450), (0x2a84, 0x3470), (0x2a8c, 0x3478), (0x2ac8, 0x34b4),
    (0x4080, 0x4a8c), (0x4094, 0x4aa0), (0x409c, 0x4aa8), (0x415c, 0x4b68),
    (0x4168, 0x4b74), (0x41a4, 0x4bb0), (0x41cc, 0x4bd8), (0x41e8, 0x4bf4),
    (0x41f8, 0x4c04), (0x4234, 0x4c40), (0x49a0, 0x53a8), (0x49d0, 0x53d8),
    (0x49ec, 0x53f4), (0x4a00, 0x5408), (0x5ba8, 0x6564), (0x5e14, 0x67d0),
)
# 主校准值和 0x70..0x78 的九个通道，读取长度以 iOS 16 的字段为准。
CALIBRATION = ((0x0474, 0x0f88), (0x0490, 0x0fa4), (0x04c0, 0x0fd4))
RAILS = ((0x3e4c, 0x4868), (0x3e84, 0x489c))
CODE = EVENTS + GPIO + CALIBRATION + RAILS


def sections(kernel, bundle):
    """（__text 地址, 内容）、（__const 地址, 内容）。"""
    found = {(seg["name"], part["name"]): (part["addr"], kernel.read(part["addr"], part["size"]))
             for seg in kernel.ksegments(bundle) for part in seg["sections"]}
    return found["__TEXT_EXEC", "__text"], found["__TEXT", "__const"]


def immediate(word):
    """这条指令立即数的位置。"""
    return 0xffff << 5 if word & 0x7f800000 in (0x52800000, 0x72800000) else 0xfff << 10       # MOVZ / MOVK；CMP / ADD


def convert(host, native):
    code, word = bytearray(host), lambda data, at: struct.unpack_from("<I", data, at)[0]
    put = lambda at, value: struct.pack_into("<I", code, at, value)
    pairs = [(at, src, immediate(word(host, at))) for at, src in CODE] + [(at, src, 0x1ff << 12) for at, src in COPIES]      # LDUR / STUR
    for at, src, field in pairs:
        old, new = word(host, at), word(native, src)
        if (old ^ new) & ~field:
            raise ValueError(f"PMU 指令不对应：{at:#x} / {src:#x}")
        put(at, new)
    for at, base in ((0x1a60, 0x30), (0x1b40, 0x70)):           # 两次向量复制的尾 16 字节从 +14 改为 +9
        put(at, word(host, at) & ~(0x1ff << 12) | (base + EVENT_BYTES - 16) << 12)

    # GPIO 只到 21，解码出的更高三位不得覆盖有效的低位引脚
    put(0x151c, 0x2a0903e8)                                     # mov w8, w9
    put(0x1520, 0x14000008)                                     # b 0x1540

    # 供电轨从 33 个变 29 个：范围掩码用原机的，清掉多出的 bit 32
    code[0x3e6c:0x3e74] = native[0x4888:0x4890]
    put(0x3e74, word(host, 0x3e74) & ~(0xffff << 5))
    # 原机对轨 1、5、14、21 多写一个模式寄存器；and w23, w23, #1 提前到保存参数处，日志仍读没截断的 w3
    put(0x3dfc, 0x12000077)                                     # and w23, w3, #1
    put(0x3e1c, 0x2a0303e9)                                     # mov w9, w3
    code[0x3ea0:0x3eb0] = native[0x48b8:0x48c8]
    put(0x3eb0, word(native, 0x48c8) & ~31 | 23)                # tbz w23, #0, 0x3ef4

    # 睡眠和唤醒时 D2255 没有对 0xa0b 的读改写：跳过，保留后面要用的那个常量
    for start, end in ((0x1e08, 0x1e50), (0x2438, 0x2480)):
        put(start, word(host, start + 8))
        put(start + 4, 0x14000000 | (end - start - 4) // 4)
    return code


class Pmu(KernelStep):
    id = "kc.pmu"
    after = ("kc.boot_volumes",)
    note = "电源管理芯片换成原机的 D2255"

    def edit(self, ctx, ed):
        (text, code), (const, host) = sections(ed.kernel, HOST)
        (_, native), (_, source) = sections(Kernel(firmware.get(f"{ctx.native}-{ctx.t['native']['build']}/kernel.raw")), NATIVE)
        for name, pair in ("stock", (code, host)), ("native", (native, source)):
            if tuple(sha256(part).hexdigest() for part in pair) != DIGESTS[name]:
                raise ValueError(f"PMU 驱动不是预期的版本（{name}）")
        ed.write(text, code, bytes(convert(code, native)))
        for at, src, size in TABLES:
            ed.write(const + at, host[at:at + size], source[src:src + size])
        old, new = b"<string>pmu,d2365</string>", b"<string>pmu,d2255</string>"
        if ed.kernel.xml.count(old) != 1:
            raise ValueError("D2365 的 IONameMatch 不唯一")
        ed.set_prelink_info(ed.kernel.xml.replace(old, new))
