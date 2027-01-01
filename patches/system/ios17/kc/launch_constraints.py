"""启动约束的判定函数直接放行：KPlooshFinder 认得 16.6 的，认不出 17.6.1 的；同一个函数，改法照它。"""
from patches.lib.kernel.step import KernelStep

EDITS = ((0xfffffff005d41900, 0xa9ba6ffc, 0x52800000),      # mov w0, #0
         (0xfffffff005d41904, 0xa90167fa, 0xd65f03c0))      # ret


class LaunchConstraints(KernelStep):
    id = "kc.launch_constraints"
    note = "不查启动约束"

    def edit(self, ctx, ed):
        for site in EDITS:
            ed.write(*site)
