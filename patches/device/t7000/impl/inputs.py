"""Extract J96/N66 firmware and native N56 hardware inputs."""
from contextlib import contextmanager
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import zipfile

from core.context import REPO as REPO_PATH
REPO = Path(REPO_PATH)

IMG4 = REPO / "tools/img4lib/img4"
DT_PARSE = REPO / "tools/devicetree-parse/devicetree-parse"
# 各机型的 4345 固件文件名前缀：N56 是 barbera，N61（iPhone 6）是 tempranillo。
WIFI_PREFIX = {"n56": "barbera", "n61": "tempranillo"}
WIFI_EXTENSIONS = ("trx", "clmb", "txcb")


def wifi_files(native="n56"):
    prefix = WIFI_PREFIX.get(native)
    if prefix is None:
        raise ValueError(f"未登记的 Wi-Fi 固件前缀: {native}")
    return tuple(f"{prefix}.{ext}" for ext in WIFI_EXTENSIONS)


WIFI_FILES = wifi_files()


def copy_member(archive, name, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(name) as source, output.open("wb") as dest:
        shutil.copyfileobj(source, dest, 8 * 1024 * 1024)


def extract(archive, board, build, directory):
    manifest = plistlib.loads(archive.read("BuildManifest.plist"))
    if manifest["ProductBuildVersion"] != build:
        raise ValueError(f"{board} needs {build}")
    identity = next(i for i in manifest["BuildIdentities"]
                    if i["Info"]["DeviceClass"].lower() == board)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "BuildManifest.plist").write_bytes(plistlib.dumps(manifest))
    entries = {key: identity["Manifest"][key]["Info"]["Path"]
               for key in ("KernelCache", "DeviceTree", "StaticTrustCache", "OS")}
    for key in ("KernelCache", "DeviceTree", "StaticTrustCache"):
        copy_member(archive, entries[key], directory / key)
    subprocess.run([str(IMG4), "-i", str(directory / "KernelCache"), "-o",
                    str(directory / "kernel.raw")], check=True, capture_output=True)
    subprocess.run([str(IMG4), "-i", str(directory / "DeviceTree"), "-o",
                    str(directory / "DeviceTree.raw")], check=True, capture_output=True)
    with (directory / "DeviceTree.jsonc").open("w") as output:
        subprocess.run([str(DT_PARSE), str(directory / "DeviceTree.raw")],
                       stdout=output, check=True)
    return entries


@contextmanager
def mounted(image, directory):
    from core import dmg as dmgs
    root = dmgs.attach(image, directory)
    try:
        yield Path(root)
    finally:
        dmgs.detach(directory)


def prepare(source, archives, build, board="n56ap", native="n56", native_build="16H88"):
    source.mkdir(parents=True, exist_ok=True)
    for name, board_name, version in (("j96", "j96ap", build), ("n66", "n66ap", build)):
        print(f"提取 {board_name} {version}", flush=True)
        with zipfile.ZipFile(archives[name]) as archive:
            entries = extract(archive, board_name, version, source / name)
    print(f"提取 {board} 原生硬件输入", flush=True)
    with zipfile.ZipFile(archives[native]) as archive:
        entries = extract(archive, board, native_build, source / native)
        with tempfile.TemporaryDirectory(prefix=f"{native}-fw-", dir=source.parent) as temporary:
            temporary = Path(temporary)
            image = temporary / f"{native}.dmg"
            copy_member(archive, entries["OS"], image)
            with mounted(image, temporary / "root") as root:
                firmware = root / "usr/share/firmware/wifi/C-4345__s-B1"
                output = source / f"{native}/firmware/C-4345__s-B1"
                output.mkdir(parents=True, exist_ok=True)
                for name in wifi_files(native):
                    shutil.copy2(firmware / name, output / name)
    return source


def outputs_for(native="n56"):
    return ("j96/KernelCache", "j96/kernel.raw", "j96/StaticTrustCache",
            "n66/kernel.raw", "n66/DeviceTree.jsonc", f"{native}/kernel.raw",
            f"{native}/DeviceTree.jsonc",
            *(f"{native}/firmware/C-4345__s-B1/{name}" for name in wifi_files(native)))


OUTPUTS = outputs_for()


def generate(native_src, n66, j96, out, *, build, board="n56ap", native="n56", native_build="16H88"):
    return prepare(Path(out), {native: Path(native_src), "n66": Path(n66), "j96": Path(j96)}, build,
                   board=board, native=native, native_build=native_build)
