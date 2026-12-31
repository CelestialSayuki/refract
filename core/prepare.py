"""离线机型数据入口。与安装系统表、已连接的设备、卷表完全分开。"""
import argparse
from contextlib import ExitStack
import hashlib
import importlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import zipfile
from xml.parsers.expat import ExpatError

from core import prepare_images, target
from ports.ipsw_sources import SOURCES


def profiles():
    """只读各机型的 PREPARE，任何可安装的目标都不能走这个入口。"""
    result = {}
    for board in target.devices():
        module = importlib.import_module(f"ports.{board}")
        for system, source in getattr(module, "PREPARE", {}).items():
            release = target.system(system)
            if system in module.PORTS or not release.get("prepare_only"):
                raise ValueError(f"Invalid offline registration {board}-{system}")
            dev = target.device(board)
            native = dev["native"]
            name = f"{board}-{system}"
            original = native["ipsw"]
            result[name] = {
                "target": name, "mode": "offline-data", "installable": False, "bootable": False,
                "soc": dev["soc"], "ram_mib": dev["memory"]["size"] >> 20,
                "cellular_hardware": bool(dev.get("baseband")),
                "native": {"model": board.upper(), "product": dev["product"], "build": native["build"],
                           "os_version": original.rsplit("_", 3)[1], "ipsw": original,
                           "sha256": SOURCES[original]["sha256"]},
                "donor": {**source, **{k: release[k] for k in ("os_version", "build", "ipsw", "sha256")}},
            }
    return result


def _save(output, report, files):
    """打完包才发布，拒绝覆盖文件和链接。ZIP 内只存相对路径，时间戳固定。"""
    def write(archive, name, data):
        info = zipfile.ZipInfo(name)
        info.create_system = 3
        info.external_attr = 0o100644 << 16
        archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)

    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "data.zip"
        with zipfile.ZipFile(staged, "x") as archive:
            write(archive, "profile.json", (json.dumps(report, sort_keys=True, indent=2) + "\n").encode())
            for name, (_, data) in sorted(files.items()):
                write(archive, "overlay/" + name, data)
        os.link(staged, output)


def run(profile, *, ipsw_dir=None, roots=None, output=None):
    if output is not None:
        if not ipsw_dir and not roots:
            raise ValueError("Choose --ipsw-dir or --roots to produce model data")
        if output.suffix.lower() != ".zip" or os.path.lexists(output):
            raise ValueError("Choose a new .zip output file")
        if not output.parent.is_dir():
            raise ValueError(f"Output directory does not exist: {output.parent}")
    report = dict(profile)
    with ExitStack() as stack:
        if ipsw_dir:
            entries = {}
            for key in ("donor", "native"):
                if key == "native" and not output and not (ipsw_dir / profile[key]["ipsw"]).exists():
                    continue
                entries[key] = stack.enter_context(prepare_images.verified(ipsw_dir, profile[key]))
            report["verified_images"] = {k: index for k, (_, index) in entries.items()}
            if output:
                donor = stack.enter_context(prepare_images.os_root(*entries["donor"], output.parent))
                native = stack.enter_context(prepare_images.os_root(*entries["native"], output.parent))
                roots = native, donor
        if not roots:
            return report
        module = importlib.import_module(f"patches.device.{profile['soc']}.rootfs.prepare_data")
        files, missing = module.compose(profile, *roots)
        report["missing"] = missing
        report["files"] = {key: {"source": origin, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                           for key, (origin, data) in sorted(files.items())}
    if output:
        _save(output, report, files)
    return report


def main(argv):
    choices = profiles()
    parser = argparse.ArgumentParser(prog="refract.py prepare", allow_abbrev=False,
                                     description="Prepare offline model data only. No installation or boot.")
    parser.add_argument("--target", choices=sorted(choices), help="omit to list preparation targets")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ipsw-dir", type=Path, help="check local IPSWs and index their OS images")
    group.add_argument("--roots", type=Path, nargs=2, metavar=("NATIVE", "DONOR"),
                       help="read already accessible native and donor System folders")
    parser.add_argument("--output", type=Path, metavar="NEW.zip", help="write model data to a new ZIP")
    parser.add_argument("--json", action="store_true", help="print machine-readable report")
    args = parser.parse_args(argv)
    if not args.target and (args.ipsw_dir or args.roots or args.output):
        parser.error("--target is required when reading or writing files")
    try:
        if args.target:
            result = run(choices[args.target], ipsw_dir=args.ipsw_dir, roots=args.roots, output=args.output)
        else:
            result = choices
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, plistlib.InvalidFileException,
            ExpatError, subprocess.CalledProcessError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, sort_keys=True, indent=2))
        return 0
    print("Offline model data only. Installation and boot are unavailable.")
    for item in ([result] if args.target else result.values()):
        hw, src = item["native"], item["donor"]
        variant = "Wi-Fi + Cellular" if item["cellular_hardware"] else "Wi-Fi"
        print(f"{item['target']}   {hw['product']} {variant}   iPadOS {src['os_version']} ({src['build']})   "
              f"donor {src['model']} / {src['product']}")
    if args.target:
        hw, src = result["native"], result["donor"]
        print(f"Native  {hw['ipsw']}\nDonor   {src['ipsw']}")
        for role, images in result.get("verified_images", {}).items():
            print(f"SHA-256 OK   {role}")
            for name, image in images.items():
                print(f"  {name}  {image['path']}" + ("  [AEA]" if image["aea"] else ""))
        if "files" in result:
            print(f"Prepared {len(result['files'])} files" + (f" in {args.output}" if args.output else " (dry run)"))
            for name in result["missing"]:
                print(f"Missing optional model data   {name}")
    return 0
