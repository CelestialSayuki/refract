"""MAP_JIT 按 macOS 规则放行：不再要求 iOS 的 dynamic-codesigning 授权。

iOS 的 AMFI 在 proc_check_map_anon（0xfffffff005ba901c）里对带 MAP_JIT 的匿名映射查 dynamic-codesigning，
没有就拒（mmap 回 EINVAL）。macOS 程序没有这个授权（macOS 只对强化运行时要 allow-jit），于是所有 macOS 进程的
JavaScriptCore 都拿不到 JIT、只能解释执行：Apple ID 两步验证页面脚本 22 秒跑不完，WebView 超时一直转圈（-7019）。
保留"设备首次解锁前不许 JIT"那一支，只把授权判断的结果改成放行（orr w0, w8, w9 → mov w0, #0）。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITE = 0xfffffff005ba90d8
OLD, NEW = 0x2A090100, 0x52800000          # orr w0, w8, w9（出错或无授权 → 拒）→ mov w0, #0


class AmfiMapJit(Patch):
    id = "kc.amfi_map_jit"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "MAP_JIT 不要求 dynamic-codesigning（macOS 程序的 JavaScriptCore 才有 JIT）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(SITE, 4)
        if struct.unpack_from("<I", data, off)[0] != OLD:
            raise ValueError("AMFI proc_check_map_anon 变化")
        struct.pack_into("<I", data, off, NEW)
        out = ctx.wk("kc.amfi-map-jit.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
