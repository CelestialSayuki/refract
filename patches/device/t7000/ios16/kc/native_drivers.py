"""给剥过的 tvOS 16.6 内核扩容，再搬进它没有的驱动：先从 15.8.8 整批搬（carry.py），再从原机 12.5.8 搬充电、马达、面板和显示供电（t7000/kc/native.py）。

扩容会挪动原有驱动，按现有地址改内核的步骤都排在前面。引擎一个进程只认一份移植配置，所以各开一个进程。
"""
import os
import sys
from pathlib import Path

from core.context import REPO
from patches.device.t7000.kc import native_build
from patches.lib.epitaxy import show
from patches.lib.epitaxy.classes import port
from patches.lib.kernel import kc_expand
from patches.lib.kernel.step import KernelStep
from patches.lib.model import device_model

SIZES = (0x300000, 0x100000, 0x100000, 0x100000)       # 代码、只读数据、数据、plist 各扩多少


def build(input_path, output_dir, *, model):
    output_dir, native = Path(output_dir), f"{model.lower()}-16"

    def shared():
        base = kc_expand.build(input_path, output_dir / "expand", sizes=SIZES, allow_base_move=True)["output_kernel"]
        return show.aid([sys.executable, "-m", "patches.lib.epitaxy.classes.carry_build", str(base), str(output_dir / "shared")], cwd=REPO,
                        env={**os.environ, "REFRACT_PORT": "patches.device.t7000.ios16.kc.carry", "REFRACT_NATIVE": model.lower(), "PYTHONDONTWRITEBYTECODE": "1"})
    with show.card():
        return dict(output_kernel=str(native_build.build(shared, output_dir / "native", native)))


class NativeDrivers(KernelStep):
    id = "kc.native_drivers"
    requires = ("kc.base", "kc.strip")
    after = ("kc.lse_emul", "kc.apfs_unenc", "kc.pmu_null", "kc.touch_personality", "kc.sandbox_builtin", "kc.sandbox_protobox",
             "kc.sandbox_platform", "kc.sandbox_collection", "kc.usb_device", "kc.wifi")
    note = "扩容并搬入 15.8.8 和原机 12.5.8 的驱动"

    def ahead(self, ctx):
        port.ahead("patches.device.t7000.ios16.kc.carry", REFRACT_NATIVE=device_model(ctx).lower())

    def build(self, ctx, source, work):
        return build(source, work, model=device_model(ctx))
