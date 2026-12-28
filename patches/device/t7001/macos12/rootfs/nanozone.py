"""libmalloc 默认不启用 nano zone（等价 MallocNanoZone=0）。

nano zone 要在固定的高地址预留一大片虚拟空间（macOS 上在 0x6000_0000_0000 一带，按区域签名定位）；
J81 借用的 iOS 15 内核用户地址空间只有 256GB（见 kc.vm_max_address），这个地址不存在，每个进程启动都要走一遍
预留失败，打印 "nano zone abandoned due to inability to preallocate reserved vm space" 后退回普通 zone。
nano 抢不到地址，只是启动时白打一行日志；这里让它一开始就不启用，不再预留、不再打印。

_nano_common_init（0x180149e5c）先把全局 _malloc_engaged_nano（0x1d928a338）置成「标志为 0 则 2（nano v2）」，
再看环境变量 MallocNanoZone：'0' 置 0，'1'/'V1'/'V2' 置 2，没设就保持默认；只有结果为 2 才调 _nanov2_init。
把默认值那条 cset w8, eq 改成 mov w8, #0：没设环境变量时默认 0，nano 不初始化；显式设 MallocNanoZone=1 仍能打开，行为不变。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    (0x180149EFC, 0x1A9F17E8, 0x52800008),     # cset w8, eq → mov w8, #0（默认不启用 nano v2）
)


def apply(paths):
    return patch_words(paths, SITES)
