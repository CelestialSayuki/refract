"""J85 内核上 xnu 移植的挂钩点：和 iPad Air 2 的同一份（patches/system/macos12/kc/xnu_sites.py，构建时换算），这里只写 A7 不同的。

地址不同的在 moved.py；这里是原指令不同的几处（GPU 命令队列、共享客户端、显示的 getBlock 是另一份代码）和编译选项。
"""
from patches.system.macos12.kc.xnu_sites import *              # noqa: F403
from patches.system.macos12.kc import xnu_sites as air2

_WORDS = {"iogpu_queue": (0x39562008,), "iogpu_shared": (0x7100303f,), "adbe_getblock": (0xd10103ff,)}
SITES = {name: dict(site, words=_WORDS.get(name, site["words"])) for name, site in air2.SITES.items()}

# IOGPU_A7：放行 AGXMetalA7 直发的选择子；睡眠时要清的 PMGR 暂存寄存器只在 A8X 上核对过，不带
DEFINES = {name: value for name, value in air2.DEFINES.items() if not name.startswith("BOOTSTATE_")} | {"IOGPU_A7": "1"}
