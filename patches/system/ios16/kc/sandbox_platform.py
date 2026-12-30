"""平台 profile（日志里的 "System Policy"）换成 iOS 16.7.16 内核里的那份：取自所装系统镜像自己的 IPSW（iPhone 8 Plus、iPad 5 的内核里逐字节相同）。

tvOS 16.6 的平台 profile 按 tvOS 写，iPhone 用户态会被它拒掉，例如（第 26 轮）：
CommCenter iokit-open-user-client RootDomainUserClient、ptpd iokit-open-user-client
IOUSBDeviceInterfaceUserClient、duetexpertd/suggestd file-read-metadata。

两边 Sandbox.kext 同源：192 个操作名逐个相同，求值函数（0xad0 字节）与平台 profile 初始化用到的
三个解析函数逐条指令相同。初始化处（0xfffffff0065c2c08 起）只有和这份 profile 配套的参数不同，
照 iOS（iPhone 8 Plus 0xfffffff0064fd794 起）改：
  地址/大小   0xfffffff0059df730/0x188d9 → 新位置/0x19779
  [x0+0x30]   0x20 → 0x2c
  [x0+0x18]   ldr q0 ← 0xfffffff0059df690 (0x20, 0x198) → 原地改成 (0x2c, 0x1a0)（只有这一处引用）
  [x0+0x28]   0xb7e0 → 0xbb30
  解析参数    w1 0x14 → 0x20；w1 3 → 9
iOS profile 比原位置大 0xea0，放到 __PLK_TEXT_EXEC 里一段未占用的零填充（只读取，不执行）。
"""
import struct

from core import firmware
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.epitaxy import isa
from patches.lib.kernel.step import KernelStep

IOS_SIZE = 0x19779
IOS_HEADER = bytes.fromhex("00003217ba0600000000090000005200")

# __PLK_TEXT_EXEC 零填充 0xfffffff0066c6034+0x3afcc，剥掉 AppleANXDPTX 腾出来的；J81 留着这个驱动，改从别处分配
GAP = 0xfffffff0066c6040
GAP_END = 0xfffffff0066c6034 + 0x3afcc
Q0_DATA = 0xfffffff0059df690

# (地址, 原指令, 新指令)；ADRP/ADD 在 edit() 里按新位置算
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


def ios_data(ctx, header, size):
    """所装系统自己的内核里以 header 开头的那块数据。"""
    board = ctx.t["userland"]
    data = firmware.get(f"{board}-{ctx.t['source_profiles'][board]['build']}/kernel.raw").read_bytes()
    if data.count(header) != 1:
        raise ValueError(f"{board} 的内核里认不出这份沙盒数据")
    at = data.index(header)
    return data[at:at + size]


class SandboxPlatform(KernelStep):
    id = "kc.sandbox_platform"
    after = ("kc.strip", "kc.pmu_null")
    note = "平台 profile 换 iOS 版"

    def edit(self, ctx, ed):
        blob = ios_data(ctx, IOS_HEADER, IOS_SIZE)
        if GAP + IOS_SIZE > GAP_END:
            raise ValueError("放不下 iOS 平台 profile")
        target = GAP if not any(ed.kernel.read(GAP, IOS_SIZE)) else allocate_prelink(ed.kernel, IOS_SIZE)
        ed.place(target, blob)
        ed.write(ADRP, OLD_ADRP, isa.adrp(ADRP, target, 8))
        ed.write(ADD, OLD_ADD, isa.add_lo12(target, 8))
        for site in EDITS:
            ed.write(*site)
        ed.write(Q0_DATA, struct.pack("<QQ", 0x20, 0x198), struct.pack("<QQ", 0x2c, 0x1a0))
