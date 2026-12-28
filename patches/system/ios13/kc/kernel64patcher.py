"""Kernel64Patcher 的 13 专用启动补丁；启动补丁误改的一个 APFS 诊断字符串字节还原。"""
from pathlib import Path

from patches.lib.kernel.step import KernelStep

APFS_STRING = 0xaa6577


class Kernel64Patcher(KernelStep):
    id = "kc.kernel64patcher"
    note = "Kernel64Patcher -b13 -n"

    def build(self, ctx, source, work):
        output = Path(ctx.wk("kc.kernel64patcher.raw"))
        ctx.tools.kernel64patcher(source, str(output), ["-b13", "-n"])
        data = bytearray(output.read_bytes())
        data[APFS_STRING] = Path(ctx.wk("kc.stock.raw")).read_bytes()[APFS_STRING]
        output.write_bytes(data)
        return dict(output_kernel=str(output))
