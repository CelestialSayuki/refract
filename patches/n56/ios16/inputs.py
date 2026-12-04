"""iOS 16 的构建输入：tvOS 16.6 J42d 内核，以及与 15 共用的 N56/N66 设备树（缺了按 15 的方式生成）。"""
import shutil
import subprocess
import zipfile
from pathlib import Path

OUTPUTS = (
    "../ios16-20M73/j42d/KernelCache",
    "../ios16-20M73/j42d/kernel.raw",
    "../ios15-19H422/n56/DeviceTree.jsonc",
    "../ios15-19H422/n66/DeviceTree.jsonc",
)


def generate_for(ctx):
    root = Path(ctx.derived_root)
    ios15 = (root / "../ios15-19H422").resolve()
    if not all((ios15 / rel).exists() for rel in ("n56/DeviceTree.jsonc", "n66/DeviceTree.jsonc")):
        from patches.n56.shared.impl.inputs import generate
        generate(ctx.ipsw_input("n56"), ctx.ipsw_input("n66"), ctx.ipsw_input("j96"), ios15, build="19H422")
    j42d = (root / "../ios16-20M73/j42d").resolve()
    kc, raw = j42d / "KernelCache", j42d / "kernel.raw"
    if not raw.exists():
        j42d.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ctx.ipsw_input("j42d")) as z, z.open("kernelcache.release.j42d") as s, \
                kc.open("wb") as d:
            shutil.copyfileobj(s, d)
        subprocess.run([ctx.tool("img4"), "-i", str(kc), "-o", str(raw)], check=True, capture_output=True)
