"""A7 GPU 用户态放进 13.7：做法见 device/s5l8960x/rootfs/agx/driver.py。"""
from patches.device.s5l8960x.rootfs.agx import agx, driver

# 驱动里内联读写的框架结构，13 改了布局的地方：(文件偏移, 12 的原指令, 新指令)。对照 13.7 的 AGXMetalA8 与 Metal 类型信息。
SWIZZLE = 0xab000                                               # __TEXT 末尾的空白，放 13 的默认 swizzle
DRIVER_EDITS = (
    # IOAccelResource：13 在 +0x40 插了一个字段，共享区指针移到 +0x48
    (0x03ba4, 0xf9402109, 0xf9402509),   # ldr x9, [x8, #0x40] → [x8, #0x48]
    # MTLTextureDescriptorPrivate：storageMode 0x90 → 0xa0，swizzle 0x58 的 Q → 0x54 的 I
    (0x589b4, 0xf9404b25, 0xf9405325),   # ldr x5, [x25, #0x90] → [x25, #0xa0]
    (0x589c8, 0xf9402f2a, 0xb940572a),   # ldr x10, [x25, #0x58] → ldr w10, [x25, #0x54]
    (0x7ec8c, 0xf9404ac5, 0xf94052c5),   # ldr x5, [x22, #0x90] → [x22, #0xa0]
    (0x7ec90, 0xa9459ac8, 0xb94056c8),   # ldp x8, x6, [x22, #0x58] → ldr w8, [x22, #0x54]
    (0x7eca8, 0xf94012cc, 0xa94236cc),   # ldr x12, [x22, #0x20] → ldp x12, x13, [x22, #0x20]
    (0x7ecac, 0xb9402acd, 0xf94032c6),   # ldr w13, [x22, #0x28] → ldr x6, [x22, #0x60]
    # swizzle 编码：12 每通道半字节（R G B A 0 1），13 每通道一字节（0 1 R G B A）。硬件码 4 = 0、5 = 1
    (0x58634, 0x5304192b, 0x5308292b),   # ubfx w11, w9, #4, #3 → #8
    (0x5863c, 0x5308292d, 0x5310492d),   # ubfx w13, w9, #8, #3 → #16
    (0x58640, 0x530c3929, 0x53186929),   # ubfx w9, w9, #12, #3 → #24
    (0x58644, 0x5298000e, 0x5280058e),   # mov w14, #0xc000 → #0x2c
    (0x58648, 0x72a0004e, 0xd503201f),   # movk w14, #2, lsl #16 → nop
    (0x5864c, 0x2a0e014a, 0x2a0a19ca),   # orr w10, w10, w14 → orr w10, w14, w10, lsl #6
    # 驱动自建纹理的默认 swizzle：mov #0x3210 → ldr wN, SWIZZLE
    (0x0bab0, 0x52864208, 0x184faa88), (0x0c2a8, 0x52864209, 0x184f6ac9), (0x0c864, 0x52864208, 0x184f3ce8),
    (0x0c8cc, 0x52864208, 0x184f39a8), (0x0cdc8, 0x52864209, 0x184f11c9), (0x18f98, 0xd286420a, 0x1849034a),
    (0x7f1c0, 0x52864209, 0x1815f209), (0x837c0, 0xd2864209, 0x1813c209), (0x84810, 0x52864209, 0x18133f89),
    (0x84e84, 0x52864208, 0x18130be8),
    (SWIZZLE, 0, 0x05040302),
)


class Agx(agx.Agx):
    id = "rootfs.agx"
    release = driver.Release(DRIVER_EDITS, 0x10f568, (driver.no_idle_surface(0x18705a108),))
