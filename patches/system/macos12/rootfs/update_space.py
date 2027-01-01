"""软件更新估算所需空间时，不加那 4.1 GiB 的固定“工作空间”。

12 的 +[SUInstallOperation workingSpaceForInstallSize:] 返回 max(安装大小/4, 50 MB) 再加一个固定的 0x107C00000，
Safari 这样的小更新也要先有 5.2 GB 空闲。16 GB 的机型装完系统只剩几 GB，永远装不上。只留按大小算的那部分。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    (0x18E52AD48, 0x8B130100, 0xAA1303E0),     # add x0, x8, x19 → mov x0, x19
)


def apply(paths):
    return patch_words(paths, SITES)
