"""A8 上模拟 iOS 16 用户态的 LSE 原子指令（libdispatch/libsystem_* 无条件内联了 ARMv8.1 LSE）。

实现在 patches/lib/kernel/lse_emul.py；cave 放在 strip_tv 腾出的 __PLK_TEXT_EXEC。
"""
from pathlib import Path

from patches.lib.kernel import lse_emul
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel


def build(input_path, output_dir):
    work = Path(output_dir)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    report = lse_emul.build(kernel, data, allocate_prelink, work)
    out = work / "kc.lse.raw"
    out.write_bytes(data)
    report["output_kernel"] = str(out)
    return report
