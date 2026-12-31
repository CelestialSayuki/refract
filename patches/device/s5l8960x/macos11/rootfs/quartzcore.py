"""QuartzCore（11.6）在 A7 内屏上的两处问题：WindowServer 合成正确，面板却全黑。

1. 帧缓冲格式按 ChipID 选：排除表里没有 A7（macOS 不认识它），于是选 10 位广色域 &b38 并开帧缓冲压缩；
   A7 的 Metal 驱动建不出 RGB10A8_2P_XR10（"Failed to allocate [1536 x 2048] &b38 framebuffer"）。
   各表第一项 A8（0x7000）换成 A7（0x8960），走 BGRA、不压缩。
2. IOMobileFramebufferGetSupportedDigitalOutModes 给出的两个数组归它自己缓存的字典所有（没有 retain），
   QuartzCore 用完却各 CFRelease 一次；再次查询、释放那个字典时就崩。去掉这两次释放（同函数另一分支本来就不释放）。
"""
from patches.lib.userland.dyld_cache import patch_words

NOP = 0xD503201F
# 依次：无 10 位、无压缩的两张、EDR 系数、旧显示管线
CHIP_TABLES = (0x186905BE0, 0x186905C58, 0x186905CA8, 0x186905CD8, 0x186905D20)
SITES = (
    *((va, 0x7000, 0x8960) for va in CHIP_TABLES),
    (0x1868BF904, 0x9400B6A1, NOP),      # bl _CFRelease：ColorElements
    (0x1868BF910, 0x9400B69E, NOP),      # bl _CFRelease：TimingElements
)


def apply(paths):
    return patch_words(paths, SITES)
