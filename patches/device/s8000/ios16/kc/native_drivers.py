"""给 iPad 5 的内核扩容，搬进它没有的驱动：先从原机 15.8.8 搬（carry.py），再从 iPhone 8 Plus 同版本搬显示供电、面板和基带的 PCIe 驱动（carry_iphone.py）。

扩容会挪动原有驱动，按现有地址改内核的步骤都排在前面。引擎一个进程只认一份移植配置，所以各开一个进程。
"""
import os
import sys
from pathlib import Path

from core.context import REPO
from patches.lib.epitaxy import show
from patches.lib.epitaxy.classes import port
from patches.lib.kernel import kc_expand
from patches.lib.kernel.step import KernelStep

SIZES = (0x100000, 0x100000, 0x80000, 0x80000)         # 代码、只读数据、数据、plist 各扩多少
CARRIES = ("carry", "carry_iphone")
PORT = "patches.device.s8000.ios16.kc."


class NativeDrivers(KernelStep):
    id = "kc.native_drivers"
    requires = ("kc.base", "kc.strip")
    note = "扩容并搬入原机 15.8.8 和 iPhone 8 Plus 的驱动"

    def ahead(self, ctx):
        for name in CARRIES:
            port.ahead(PORT + name)

    def build(self, ctx, source, work):
        work = Path(work)
        kernel = kc_expand.build(source, work / "expand", sizes=SIZES, allow_base_move=True)["output_kernel"]
        with show.card():
            for run, name in zip((show.aid, show.run), CARRIES):
                kernel = run([sys.executable, "-m", "patches.lib.epitaxy.classes.carry_build", str(kernel), str(work / name)], cwd=REPO,
                             env={**os.environ, "REFRACT_PORT": PORT + name, "PYTHONDONTWRITEBYTECODE": "1"})
        return dict(output_kernel=str(kernel))
