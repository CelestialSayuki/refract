"""CoreMedia 插件注册表（FigRegistry）的签名校验。

VideoToolbox 把 /System/Library/Video/Plug-Ins 等目录以"要校验签名"的选项加进注册表，取列表时
figRegistryAddResultItem 对每个 bundle 做 SecStaticCodeCheckValidity，要求 anchor apple（或 Apple 证书扩展 +
com.apple.* 标识）。系统卷改写后可执行文件都是 ad-hoc 重签（arm64e → arm64），全部不过（-67050/-67062），
VideoToolbox 一个编解码插件都没有（H.264 软编、HEVC 软解等全报找不到），HEIC 图片解不出像素。
信任由信任缓存保证，这里只放行：校验结果非零就丢弃该项的分支去掉。
"""
from patches.lib.userland.dyld_cache import patch_words

NOP = 0xD503201F
SITES = (
    # figRegistryAddResultItem：cbnz w22, 丢弃 → nop
    (0x188DC7158, 0x35000716, NOP),
)


def apply(paths):
    return patch_words(paths, SITES)
