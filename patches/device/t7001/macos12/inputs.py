"""J81 macOS 的 IPSW 派生输入：原机 15.8.8 的内核与设备树 im4p（按 BuildManifest 本机型条目取）；
macOS 12.6 的 KC（解压后，kext 移植的源，见 patches/system/macos12/impl/kc/kextport）。"""
import os
import shutil
import zipfile
from pathlib import Path

from core.tools import run

OUTPUTS = (
    "extracted/j81ap_ios15/kernelcache.release.ipad5b",
    "extracted/j81ap_ios15/DeviceTree.j81ap.im4p",
    "extracted/mac_21G115/kernelcache.release.mac13g.raw",
)
COMPONENTS = dict(zip(OUTPUTS[:2], ("KernelCache", "DeviceTree")))
MAC_KC = "kernelcache.release.mac13g"


def generate_for(ctx):
    from patches.device.t7001.macos12.impl.native import extract
    for rel, component in COMPONENTS.items():
        dest = Path(ctx.derived_root) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        extract(ctx, component, str(dest))
    raw = Path(ctx.derived_root) / OUTPUTS[2]
    if not raw.exists():
        raw.parent.mkdir(parents=True, exist_ok=True)
        im4p = raw.with_suffix("")
        with zipfile.ZipFile(ctx.ipsw_input("mac")) as archive, archive.open(MAC_KC) as source, \
                open(im4p, "wb") as out:
            shutil.copyfileobj(source, out, 8 << 20)
        run([ctx.tool("img4"), "-i", str(im4p), "-o", str(raw)])
        os.unlink(im4p)
