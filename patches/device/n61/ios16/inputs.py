"""N61 的构建输入：tvOS 16.6 J42d 内核 + 本机 N61 12.5.8 硬件输入 + N66/J96 15.8.8 底料。

与 N56 版的差别只有一处：原生硬件输入取 n61ap/16H88，落在 ../ios15-19H422/n61/，
设备树基底即用的就是这份（dt.base 读 n61_dt）。
"""
import shutil
import subprocess
import zipfile
from pathlib import Path

from patches.device.t7000.impl.inputs import generate as generate_inputs, outputs_for

IOS15 = outputs_for("n61")

OUTPUTS = (
    "../ios16-20M73/j42d/KernelCache",
    "../ios16-20M73/j42d/kernel.raw",
    *(f"../ios15-19H422/{name}" for name in IOS15),
)


def generate_for(ctx):
    root = Path(ctx.derived_root)
    ios15 = (root / "../ios15-19H422").resolve()
    if not all((ios15 / name).is_file() for name in IOS15):
        generate_inputs(ctx.ipsw_input("n61"), ctx.ipsw_input("n66"), ctx.ipsw_input("j96"),
                        ios15, build="19H422", board="n61ap", native="n61", native_build="16H88")
    j42d = (root / "../ios16-20M73/j42d").resolve()
    kc, raw = j42d / "KernelCache", j42d / "kernel.raw"
    if not (kc.is_file() and raw.is_file()):
        j42d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ctx.ipsw_input("j42d")) as z, z.open("kernelcache.release.j42d") as s, \
                kc.open("wb") as d:
            shutil.copyfileobj(s, d)
        subprocess.run([ctx.tool("img4"), "-i", str(kc), "-o", str(raw)], check=True, capture_output=True)
