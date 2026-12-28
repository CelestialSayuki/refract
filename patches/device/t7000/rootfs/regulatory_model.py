"""在 ramdisk 上用原生 MobileGestalt 读物理型号的小程序（regulatory_model.c）。"""
from pathlib import Path

from core.iosbuild import build_macho
from core.tools import run


def reader(ctx):
    output = Path(ctx.wk("regulatory-model/reader"))
    build_macho(Path(__file__).with_suffix(".c"), output, optimize="-Os", frameworks=("CoreFoundation",))
    run(["codesign", "-s", "-", "-f", "--digest-algorithm=sha256", str(output)])
    return str(output)
