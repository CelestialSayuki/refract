"""JavaScriptCore（11.6）一律不用 JIT。

这台机的内核（iPadOS 14.8）拒绝 MAP_JIT，JSC 建 JIT 区失败就 brk #1：系统偏好设置的"键盘""电池"、Photo Booth、
设置助理里带网页文字的页面都这样崩。环境变量 JavaScriptCoreUseJIT=0 能绕开，但 XPC 服务收不到 launchctl setenv。
这里让 VM::canUseAssembler 的 call_once 直接走"环境变量为 0"那条分支，对所有进程生效。缓存里有两份 JSC：macOS 的和 iOSSupport 的，两份都改。代价是网页脚本只解释执行。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    # adrp x0, "JavaScriptCoreUseJIT" → b +0x40（mov w8, #0）
    (0x19653CBB4, 0xB0001BA0, 0x14000010),     # /System/Library/Frameworks
    (0x1B101DF64, 0xB0001BA0, 0x14000010),     # /System/iOSSupport
)


def apply(paths):
    return patch_words(paths, SITES)
