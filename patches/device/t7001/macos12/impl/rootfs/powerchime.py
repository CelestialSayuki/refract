"""充电提示音（PowerChime）在没有 AppleSMC 的机器上不崩、不卡，插电照常响。偏移是改写层 arm64 瘦二进制的文件偏移。

-[SMCClient init] 找不到 AppleSMC 时循环等 60 秒再断言 serviceObject != IO_OBJECT_NULL；PowerMonitor 建完还断言
mSMC != nil。它订阅 com.apple.system.powersources.source，每次被拉起都等 60 秒后崩，launchd 再投递再拉起。
改成第一次找不到就释放 self、返回 nil（复用正常收尾；连接句柄为 0，dealloc 不碰 IOService），去掉 mSMC 断言。
SMC 只用于 BBIF 位和 ACSt 去重（"硬件已响过 bridge chime"）：mSMC 为 nil 时读键返回 0，ACSt 视为不存在，
走 _legacyIgnoreAttachEvent（只在开机 30 秒内忽略插电），之后照常 doChime；没有 bridgeOS 时按"未响过"处理。
"""

PATCHES = {
    "System/Library/CoreServices/PowerChime.app/Contents/MacOS/PowerChime": (
        (0x8FF8, "ba078052", "e00314aa"),       # mov w26, #0x3d → mov x0, x20
        (0x8FFC, "bb0000d0", "75220094"),       # adrp x27, … → bl objc_release
        (0x9000, "57f80710", "140080d2"),       # adr x23, … → mov x20, #0
        (0x9004, "1f2003d5", "2a000014"),       # nop → b 0x1000090ac（正常收尾，返回 nil）
        (0x9C70, "282700b4", "1f2003d5"),       # cbz x8, 断言 mSMC != nil → nop
    ),
}


def apply(rel, data):
    for off, old, new in PATCHES[rel]:
        old, new = bytes.fromhex(old), bytes.fromhex(new)
        if data[off:off + len(old)] != old:
            raise ValueError(f"{rel} 不是 21G115 版本（{off:#x}）")
        data[off:off + len(new)] = new
