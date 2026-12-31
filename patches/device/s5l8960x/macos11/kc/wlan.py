"""14.8（IO80211-832.1）的位置，做法见 system/macos12/kc/wlan.py。14 没有单独的 isScanDisallowedByAwdl，判断内联在两处。"""
from patches.system.macos12.kc import wlan

CHECK = 0xfffffff006343ad0
FALLBACK = 0xfffffff006343b28
PROC_PID_GOT = 0xfffffff006ec4028
SITES = (
    (0xfffffff00633bbd8, 20, True, ((-0x2c, 0xf9400054), (8, 0x370000c0), (0x34, 0xeb08029f))),
    (0xfffffff006361920, 20, False, ((-0x28, 0xaa0103f4), (8, 0x370000c0), (0x34, 0x6b08029f))),
    (0xfffffff0063867ac, 21, True, ((-0x20, 0x926cfaa8), (4, 0x37000140))),
)
SCAN_SITES = (
    (0xfffffff006380cc8, (0x52800079, 0x1400001e), (0x14000013, 0x1400001e)),   # startScan：mov w25, #3（只读缓存）→ b 不受限的那条路
    (0xfffffff00637f64c, (0xf9400a68,), (0x17ffffd5,)),                         # startScanMultiple：同上
    (0xfffffff0063816c4, (0x52808888, 0x72bc1048, 0x321f0113), (0x52808888, 0x72bc1048, 0x528000b3)),   # 结果取完返回 EIO
)


class Wlan(wlan.Wlan):
    id = "kc.wlan"
    after = ("kc.boot_words",)
    layout = (CHECK, FALLBACK, PROC_PID_GOT, SITES, SCAN_SITES, None)          # 14 的 scanDone 还没有对照
