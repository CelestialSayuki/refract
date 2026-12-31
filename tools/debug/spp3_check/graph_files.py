#!/usr/bin/env python3
"""给 graph_check 准备一个目录：graph_files.py <macOS 12.6 的系统根目录> <J81 参数 plist> <输出目录> [目录在目标机上的路径]。

用 rootfs/speaker_dsp.py 从原版图和均衡生成，和装进系统的内容相同，只有参数文件的路径换成输出目录里的那份。
产物里有 Apple 的文件，不能提交。
"""
import os
import plistlib
import sys
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "core/target.py").exists())
sys.path.insert(0, str(ROOT))
os.environ.setdefault("REFRACT_DEVICE", "j81")

from core import target as target_  # noqa: E402
from patches.system.macos12.rootfs import speaker_dsp as dsp  # noqa: E402


def main(system, parameters, out, target=None):
    system, out = Path(system), Path(out)
    target = target or str(out.resolve())
    out.mkdir(parents=True, exist_ok=True)
    params = dsp.parameters(Path(parameters).read_bytes(), target_.device(target_.current()))
    old = plistlib.loads(params)
    old["Version"] = 6
    graph = (system / dsp.GRAPH).read_bytes()
    protected = dsp.graph(graph)
    plain = protected.replace(dsp.PROTECTION_LINES.encode(), b"wire NBandEQ out ([fs] [numChansOut])\n")
    plain = plain.replace(dsp.PROTECTION_PARAMETERS.encode(), b"")
    files = {"plain.dspg": plain, "protected.dspg": protected, "no_plugin.dspg": protected.replace(b"(aufx spp3)", b"(aufx zzz9)"),
             Path(dsp.STRIP).name: dsp.strip((system / dsp.STRIP).read_bytes()), "good.plist": params, "version.plist": plistlib.dumps(old)}
    for name in ("good", "version", "missing"):
        strip = plistlib.loads(dsp.properties("good.plist"))
        strip["Boxes"][0]["Properties"][1]["Path"] = f"{target}/{name}.plist"
        files[f"{name}.propstrip"] = plistlib.dumps(strip)
    for name, data in files.items():
        (out / name).write_bytes(data)


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
