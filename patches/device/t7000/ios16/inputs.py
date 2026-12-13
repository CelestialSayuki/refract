"""iOS 16 的构建输入：tvOS 16.6 J42d 内核，以及与 iOS 15 共用的硬件输入。"""
import shutil
import subprocess
import zipfile
from pathlib import Path

from patches.device.t7000.impl.inputs import OUTPUTS as IOS15_OUTPUTS, generate as generate_inputs

OUTPUTS = (
    "../ios16-20M73/j42d/KernelCache",
    "../ios16-20M73/j42d/kernel.raw",
    *(f"../ios15-19H422/{name}" for name in IOS15_OUTPUTS),
)


def generate_for(ctx):
    root = Path(ctx.derived_root)
    ios15 = (root / "../ios15-19H422").resolve()
    if not all((ios15 / name).is_file() for name in IOS15_OUTPUTS):
        generate_inputs(ctx.ipsw_input("n56"), ctx.ipsw_input("n66"), ctx.ipsw_input("j96"), ios15, build="19H422")
    j42d = (root / "../ios16-20M73/j42d").resolve()
    kc, raw = j42d / "KernelCache", j42d / "kernel.raw"
    if not (kc.is_file() and raw.is_file()):
        j42d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ctx.ipsw_input("j42d")) as z, z.open("kernelcache.release.j42d") as s, \
                kc.open("wb") as d:
            shutil.copyfileobj(s, d)
        subprocess.run([ctx.tool("img4"), "-i", str(kc), "-o", str(raw)], check=True, capture_output=True)
