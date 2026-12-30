"""webinspectord 每 10 秒重启一次（15、16）。

它启动后发通知，2 秒没有调试端连上就退出，不看“网页检查器”开关。JavaScriptCore 收到通知时如果已经连着，就记下“断了要重连”；
它一退出，有 JS 环境的进程（amsengagementd 等）1 秒后就重连，又把它拉起来。
不记这一笔。Mac 上打开网页检查器时它会重新启动、发通知，各进程照常连上。
"""
from core.overlay import SourceOverlay

IMAGE = "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"
# Inspector::RemoteInspector::setupXPCConnectionIfNeeded 里的 strb w8, [x21, #0x30]，相对 __text
SITES = {"ios15": 0x43b974, "ios16": 0x45037c}


class WebInspector(SourceOverlay):
    id = "apple.web_inspector"
    versions = tuple(SITES)
    note = "网页调试服务没人用时不再反复重启"

    def cache_edits(self, ctx, cache):
        at = cache.images[IMAGE].sections[("__TEXT", "__text")]["vm"] + SITES[ctx.t["version"]]
        return ((at, bytes.fromhex("a8c20039"), bytes.fromhex("bfc20039")),)      # w8 → wzr
