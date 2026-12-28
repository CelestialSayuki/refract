"""MAP_JIT 不要求 com.apple.security.cs.allow-jit / dynamic-codesigning 授权。

macOS 程序的 JavaScriptCore（Safari / WebKit）用 MAP_JIT 分配可执行页，iOS 内核要求动态代码签名授权。
"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD, NEW = 0x2A090100, 0x52800000          # orr w0, w8, w9（出错或无授权 → 拒）→ mov w0, #0


class AmfiMapJit(KernelStep):
    id = "kc.amfi_map_jit"
    feature = "macos"
    note = "MAP_JIT 不要求 dynamic-codesigning（macOS 程序的 JavaScriptCore 才有 JIT）"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "AMFI_MAP_JIT")
        ed.write(site, OLD, NEW)
