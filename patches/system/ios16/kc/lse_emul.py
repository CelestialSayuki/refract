"""A7/A8 上模拟 iOS 16 用户态的 LSE 原子指令（libdispatch/libsystem_* 无条件内联了 ARMv8.1 LSE）。

实现在 patches/lib/kernel/lse_emul.py；cave 放在 strip 腾出的 __PLK_TEXT_EXEC。
"""
from patches.lib.kernel import lse_emul
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep


class LseEmul(KernelStep):
    id = "kc.lse_emul"
    after = ("kc.strip", "kc.sks_rpc", "kc.sks_data")
    note = "模拟 CPU 没有的 LSE 原子指令"

    def edit(self, ctx, ed):
        return lse_emul.build(ed.kernel, ed.data, allocate_prelink, ctx.wk("lse_emul"))
