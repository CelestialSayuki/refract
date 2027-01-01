"""把 J81 15.8.8 的 A8X 驱动搬进剥过的 tvOS 内核，清单是 system/<系统>/kc/carry_a8x.py。

扩容会挪动原有驱动，按现有地址改内核的步骤都排在前面。引擎一个进程只认一份移植配置，另开进程。
"""
import os
import sys
from pathlib import Path

from core.context import REPO
from patches.lib.epitaxy import show
from patches.lib.kernel import kc_expand
from patches.lib.kernel.step import KernelStep

OTHERS = (0x100000, 0x100000, 0x100000)                # 只读数据、数据、plist


class NativeDrivers(KernelStep):
    code = 0                    # 代码区扩多少，各系统填
    requires = ("kc.base", "kc.strip")
    after = ("kc.lse_emul", "kc.apfs_unenc", "kc.pmu_null", "kc.sandbox_builtin", "kc.sandbox_protobox", "kc.sandbox_platform",
             "kc.sandbox_collection", "kc.usb_device", "kc.sks_rpc", "kc.launch_constraints")
    note = "扩容并搬入 15.8.8 的驱动"

    def build(self, ctx, source, work):
        base = kc_expand.build(source, Path(work) / "expand", sizes=(self.code, *OTHERS), allow_base_move=True)["output_kernel"]
        return dict(output_kernel=show.run([sys.executable, "-m", "patches.lib.epitaxy.classes.carry_build", base, work], cwd=REPO,
                                           env={**os.environ, "REFRACT_PORT": f"patches.system.{ctx.t['version']}.kc.carry_a8x", "PYTHONDONTWRITEBYTECODE": "1"}))
