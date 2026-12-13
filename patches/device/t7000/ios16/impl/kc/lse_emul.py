"""A8 上模拟 iOS 16 用户态的 LSE 原子指令（libdispatch/libsystem_* 无条件内联了 ARMv8.1 LSE）。

实现在 patches/lib/lse_emul.py；cave 放在 strip_tv 腾出的 __PLK_TEXT_EXEC。
"""
from pathlib import Path

from patches.lib.kernel import Kernel
from patches.lib import lse_emul
from .sep_support import allocate


def build(input_path, output_dir):
    work = Path(output_dir)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    report = lse_emul.build(kernel, data, allocate, work)
    out = work / "kc.lse.raw"
    out.write_bytes(data)
    report["output_kernel"] = str(out)
    return report
