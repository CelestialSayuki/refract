"""关闭 JavaScriptCore 的 Gigacage（iPad Air 2 用户态只有 36-bit VA，放不下 80–96GB 保留映射）。

macOS 12.6 的 JavaScriptCore 按 macOS 默认启用 large gigacage：ensureGigacage 先经
shouldBeEnabled() 检查环境，再 mmap 一块 maxAlignment=32GB、totalSize=80–96GB 的虚拟保留区。
J81 借用的 iOS 15 内核对用户地址空间的上限是 0x1000000000（64GB 以下），这块映射必然
ENOMEM，ensureGigacage 走 FATAL/BRK，WebContent 启动即 SIGTRAP（Safari 打不开网页）。
WebKit 本来就支持 GIGACAGE_ENABLED=0 取消 Gigacage，但 XPC 服务不继承 shell/launchctl 环境。

shouldBeEnabled() 的 once 回调（0x198a3a14c）先置 shouldBeEnabledHasBeenCalled=1（后面
forbidDisablingPrimitiveGigacage 的断言要用），随后才决定是否置 shouldBeEnabled=1。在置完
前者之后直接跳到恢复栈帧的 epilogue，让 shouldBeEnabled 保持 0，等价于 GIGACAGE_ENABLED=0：
ensureGigacage 直接返回、caged() 走非 Gigacage 路径，禁用断言也因 !shouldBeEnabled 通过。
"""
from patches.lib.dyld_cache import patch_words

SITES = (
    # JavaScriptCore shouldBeEnabled()::call_once 回调：strb w8, [x20, #0x14] 之后
    # adrp x8, #0x1d6dfd000 → b 0x198a3a260（恢复 x29/x30/x20/x19 与 sp 后返回）
    (0x198A3A178, 0xF01F1E08, 0x1400003A),
)


def apply(paths):
    return patch_words(paths, SITES)
