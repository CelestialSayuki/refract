"""给剥过的 tvOS 16.6 内核扩容，再搬进它没有的驱动：先从 15.8.8 整批搬（carry.py），再从原机 12.5.8 搬充电、马达、面板和显示供电（t7000/impl/kc/native.py）。

引擎一个进程只认一份移植配置，所以各开一个进程。
"""
import os
import sys
from pathlib import Path

from core.context import REPO
from patches.device.t7000.impl.kc import native_build
from patches.lib.epitaxy import show
from patches.lib.kernel import kc_expand

SIZES = (0x300000, 0x100000, 0x100000, 0x100000)       # 代码、只读数据、数据、plist 各扩多少


def build(input_path, output_dir, *, model):
    output_dir = Path(output_dir)
    base = kc_expand.build(input_path, output_dir / "expand", sizes=SIZES, allow_base_move=True)["output_kernel"]
    out = show.run([sys.executable, "-m", "patches.lib.epitaxy.classes.carry_build", str(base), str(output_dir / "shared")], cwd=REPO,
                   env={**os.environ, "REFRACT_PORT": "patches.device.t7000.ios16.impl.kc.carry", "REFRACT_NATIVE": model.lower(), "PYTHONDONTWRITEBYTECODE": "1"})
    return dict(output_kernel=str(native_build.build(out, output_dir / "native", f"{model.lower()}-16")))
