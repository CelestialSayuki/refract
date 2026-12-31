"""SkyLight（11.6）按 72 dpi 报内屏：“关于本机”写 36 英寸，显示模式只有 1x，没有 HiDPI。

WS::Displays::GenerateModeListForDisplay 把物理宽不超过 6.5 英寸的屏当小屏，一律取 72 dpi。
IOMobileFramebufferGetDisplayArea 上机读到 6.28 × 4.71 英寸（长边在前），两边都落进这个分支，
所以不能像 t7001 那样去掉分支改按实际宽算（会得出 244 ppi）；直接把分支里的 72.0 换成面板的 326.0。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = ((0x184BD8924, 0x52A85208, 0x52A87468),)      # mov w8, #0x42900000（72.0f）→ #0x43a30000（326.0f）


def apply(paths):
    return patch_words(paths, SITES)
