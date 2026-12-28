"""平台 profile（日志里的 "System Policy"）换成 iPhone 8 Plus 16.7.16 内核里的那份。

tvOS 16.6 的平台 profile 按 tvOS 写，iPhone 用户态会被它拒掉，例如（第 26 轮）：
CommCenter iokit-open-user-client RootDomainUserClient、ptpd iokit-open-user-client
IOUSBDeviceInterfaceUserClient、duetexpertd/suggestd file-read-metadata。

两边 Sandbox.kext 同源：192 个操作名逐个相同，求值函数（0xad0 字节）与平台 profile 初始化用到的
三个解析函数逐条指令相同。初始化处（0xfffffff0065c2c08 起）只有和这份 profile 配套的参数不同，
照 iOS（0xfffffff0064fd794 起）改：
  地址/大小   0xfffffff0059df730/0x188d9 → 新位置/0x19779
  [x0+0x30]   0x20 → 0x2c
  [x0+0x18]   ldr q0 ← 0xfffffff0059df690 (0x20, 0x198) → 原地改成 (0x2c, 0x1a0)（只有这一处引用）
  [x0+0x28]   0xb7e0 → 0xbb30
  解析参数    w1 0x14 → 0x20；w1 3 → 9
iOS profile 比原位置大 0xea0，放到 __PLK_TEXT_EXEC 里一段未占用的零填充（只读取，不执行）。
"""
import json
import struct
from pathlib import Path

from core import firmware
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import isa

IOS_KERNEL = "d21-20H392/kernel.raw"
IOS_BLOB, IOS_SIZE = 0xfffffff0052399c0, 0x19779
IOS_HEADER = bytes.fromhex("00003217ba0600000000090000005200")

# __PLK_TEXT_EXEC 零填充 0xfffffff0066c6034+0x3afcc，剥掉 AppleANXDPTX 腾出来的；J81 留着这个驱动，改从别处分配
GAP = 0xfffffff0066c6040
GAP_END = 0xfffffff0066c6034 + 0x3afcc
Q0_DATA = 0xfffffff0059df690

# (地址, 原指令, 新指令)；ADRP/ADD 在 build() 里按新位置算
EDITS = (
    (0xfffffff0065c2c10, 0x52911b29, 0x5292ef29),   # mov  w9, #0x88d9 → #0x9779
    (0xfffffff0065c2c14, 0x72a00029, 0x72a00029),   # movk w9, #1, lsl #16（不变，校验用）
    (0xfffffff0065c2c20, 0x52800408, 0x52800588),   # mov  w8, #0x20 → #0x2c
    (0xfffffff0065c2c40, 0x5296fc08, 0x52976608),   # mov  w8, #0xb7e0 → #0xbb30
    (0xfffffff0065c2c48, 0x52800281, 0x52800401),   # mov  w1, #0x14 → #0x20
    (0xfffffff0065c2c60, 0x52800061, 0x52800121),   # mov  w1, #3 → #9
)
ADRP, ADD = 0xfffffff0065c2c08, 0xfffffff0065c2c0c
OLD_ADRP, OLD_ADD = 0xb0ffa0e8, 0x911cc108


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)

    blob = Kernel(firmware.get(IOS_KERNEL)).read(IOS_BLOB, IOS_SIZE)
    if blob[:16] != IOS_HEADER:
        raise ValueError("iOS 平台 profile 头不对")
    if GAP + IOS_SIZE > GAP_END:
        raise ValueError("放不下 iOS 平台 profile")
    target = GAP if not any(kernel.read(GAP, IOS_SIZE)) else allocate_prelink(kernel, IOS_SIZE)
    gap = kernel.offset(target, IOS_SIZE)
    data[gap:gap + IOS_SIZE] = blob

    def word(address):
        return struct.unpack_from("<I", data, kernel.offset(address, 4))[0]

    if (word(ADRP), word(ADD)) != (OLD_ADRP, OLD_ADD):
        raise ValueError("平台 profile 地址指令变化")
    struct.pack_into("<I", data, kernel.offset(ADRP, 4), isa.adrp(ADRP, target, 8))
    struct.pack_into("<I", data, kernel.offset(ADD, 4), isa.add_lo12(target, 8))
    for address, old, new in EDITS:
        if word(address) != old:
            raise ValueError(f"平台 profile 参数指令变化: {address:#x}")
        struct.pack_into("<I", data, kernel.offset(address, 4), new)
    q0 = kernel.offset(Q0_DATA, 16)
    if struct.unpack_from("<QQ", data, q0) != (0x20, 0x198):
        raise ValueError("平台 profile q0 参数变化")
    struct.pack_into("<QQ", data, q0, 0x2c, 0x1a0)

    out = work / "kc.sandbox-platform.raw"
    out.write_bytes(data)
    report = dict(blob=hex(target), size=hex(IOS_SIZE), output_kernel=str(out))
    (work / "sandbox-platform.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
