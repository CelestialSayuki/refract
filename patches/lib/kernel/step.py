"""内核步骤的共同写法：一个文件一个步骤，文件名就是步骤名。

小改动实现 edit，直接改 ed；要生成中间文件、另开进程的实现 build，返回的报告里 output_kernel 是改好的内核。
"""
from core.patch import Patch
from patches.lib.kernel.image import Editor, Kernel, write_output


class KernelStep(Patch):
    layer = "kc"
    requires = ("kc.base",)

    def edit(self, ctx, ed):
        """改 ed（patches.lib.kernel.image.Editor），可以返回要记进报告的内容。"""
        raise NotImplementedError(f"{self.id} 未实现 edit")

    def build(self, ctx, source, work):
        ed = Editor(Kernel(source))
        report = self.edit(ctx, ed) or {}
        return report | dict(caves=ed.caves, output_kernel=write_output(work, self.id + ".raw", ed.data))

    def apply(self, ctx, art):
        ctx.patch_reports[self.id] = report = self.build(ctx, art, ctx.wk(self.id))
        return report["output_kernel"]
