"""只读检查 N71mAP 原机信息和两份 IPSW 资源，不依赖安装流程。"""
import hashlib
import os
import plistlib
import shutil
import tempfile
import zipfile
from pathlib import Path

from devices.n71m import DEVICE
from ports.n71m import MACOS12
from systems.macos12 import SYSTEM

IOS = DEVICE["native"]
MAC = MACOS12["source_profiles"]["mac"]


def check_phone(info):
    expected = {"ProductType": DEVICE["product"], "HardwareModel": DEVICE["model"],
                "ChipID": DEVICE["chip_id"], "BoardId": DEVICE["board_id"],
                "ProductVersion": IOS["os_version"], "BuildVersion": IOS["build"]}
    for key, value in expected.items():
        actual = info.get(key)
        if key == "HardwareModel":
            actual = str(actual).lower()
        if actual != value:
            raise ValueError(f"{key} 不匹配，预期 {value}，读到 {actual}")


def matches_phone(identity):
    return (identity["Info"]["DeviceClass"].lower() == DEVICE["model"]
            and int(str(identity["ApChipID"]), 0) == DEVICE["chip_id"]
            and int(str(identity["ApBoardID"]), 0) == DEVICE["board_id"])


def check_manifests(ios, mac):
    for manifest, version, build in ((ios, IOS["os_version"], IOS["build"]),
                                     (mac, SYSTEM["os_version"], SYSTEM["build"])):
        if (manifest.get("ProductVersion"), manifest.get("ProductBuildVersion")) != (version, build):
            raise ValueError(f"需要 {version} ({build}) 的 BuildManifest")
    if DEVICE["product"] not in ios["SupportedProductTypes"]:
        raise ValueError("固件不包含 iPhone8,1")
    # N71AP 和 N71mAP 的 BoardId、产品标识和内核文件名均相同。
    matches = [i["Manifest"] for i in ios["BuildIdentities"] if matches_phone(i)]
    if not matches:
        raise ValueError("找不到匹配的 N71mAP 固件配置")
    for identity in matches:
        for key, entry in (("DeviceTree", "dt_entry"), ("KernelCache", "kernel_entry"), ("OS", "rootfs_entry")):
            if identity[key]["Info"]["Path"] != IOS[entry]:
                raise ValueError(f"{key} 路径与 N71mAP 配置不符")
    digests = {i["DeviceTree"]["Digest"] for i in matches}
    if len(digests) != 1:
        raise ValueError("同一机型的设备树摘要不一致")
    if not any(i["Manifest"]["OS"]["Info"]["Path"] == MAC["rootfs_entry"] for i in mac["BuildIdentities"]):
        raise ValueError("找不到 Monterey 系统镜像")
    return digests.pop()


def read_source(directory, profile):
    archive = directory / profile["ipsw"]
    if archive.is_file():
        with zipfile.ZipFile(archive) as z:
            for key in ("kernel_entry", "rootfs_entry"):
                if key in profile:
                    z.getinfo(profile[key])
            files = [z.read("BuildManifest.plist")]
            if "dt_entry" in profile:
                files.append(z.read(profile["dt_entry"]))
            return files, "IPSW 目录"
    cache = directory / "cache" / DEVICE["id"] / profile["build"]
    files = [(cache / "BuildManifest.plist").read_bytes()]
    if "dt_entry" in profile:
        files.append((cache / Path(profile["dt_entry"]).name).read_bytes())
    return files, "清单缓存"


def check_inputs(directory):
    (ios, dt), ios_source = read_source(directory, IOS)
    (mac,), mac_source = read_source(directory, MAC)
    digest = check_manifests(plistlib.loads(ios), plistlib.loads(mac))
    # 19H422 的清单使用 SHA-1 标识设备树。只核实资源对应关系，不验证整个 IPSW 的签名。
    if hashlib.sha1(dt).digest() != digest:
        raise ValueError("设备树与 N71mAP 清单摘要不符")
    return ios_source, mac_source


def kernel_payload(directory, profile):
    """优先读取实际 IPSW。目录缓存只用于完整下载期间的离线内核构建。"""
    archive = directory / profile["ipsw"]
    entry = profile["kernel_entry"]
    if archive.is_file():
        with zipfile.ZipFile(archive) as z:
            manifest = plistlib.loads(z.read("BuildManifest.plist"))
            data = z.read(entry)
    else:
        cache = directory / "cache" / DEVICE["id"] / profile["build"]
        manifest = plistlib.loads((cache / "BuildManifest.plist").read_bytes())
        data = (cache / entry).read_bytes()
    if manifest["ProductBuildVersion"] != profile["build"]:
        raise ValueError(f"{entry} 版本不符")
    identities = manifest["BuildIdentities"]
    if "dt_entry" in profile:
        identities = [i for i in identities if matches_phone(i)]
    digests = {k["Digest"] for i in identities if (k := i["Manifest"].get("KernelCache"))
               and k["Info"]["Path"] == entry}
    if len(digests) != 1:
        raise ValueError(f"{entry} 无法确定唯一摘要")
    digest = digests.pop()
    algorithm = {20: "sha1", 48: "sha384"}.get(len(digest))
    if not algorithm or hashlib.new(algorithm, data).digest() != digest:
        raise ValueError(f"{entry} 清单摘要不匹配")
    return data


# 标准安装流程（ports.n71m.PORTS["macos12"]）需要的 IPSW 派生输入。
OUTPUTS = (
    "extracted/n71map_ios15/kernelcache.release.n71",
    "extracted/n71map_ios15/DeviceTree.n71map.im4p",
    "extracted/n71map_ios15/DeviceTree.n71map.jsonc",
    "extracted/mac_21G115/kernelcache.release.mac13g.raw",
)
_RAW_DT = "DeviceTree.n71map.raw"


def _copy_member(archive_path, entry, dest):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    with zipfile.ZipFile(archive_path) as archive, archive.open(entry) as source, \
            open(partial, "wb") as out:
        shutil.copyfileobj(source, out, 8 << 20)
    os.replace(partial, dest)


def generate_for(ctx):
    """从两份完整 IPSW 生成 n71m-macos12 的派生输入。已有文件由 Context.ensure_derived 跳过。"""
    from core.tools import run
    out = Path(ctx.derived_root)
    kernel, dt = out / OUTPUTS[0], out / OUTPUTS[1]
    _copy_member(ctx.ipsw_input(ctx.native), IOS["kernel_entry"], kernel)
    _copy_member(ctx.ipsw_input(ctx.native), IOS["dt_entry"], dt)
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / _RAW_DT
        run([ctx.tool("img4"), "-i", str(dt), "-o", str(raw)])
        parsed = run([ctx.tool("devicetree-parse"), str(raw)]).stdout
    jsonc = out / OUTPUTS[2]
    jsonc.parent.mkdir(parents=True, exist_ok=True)
    jsonc.write_bytes(parsed)
    mac = out / OUTPUTS[3]
    mac.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        im4p = Path(tmp) / MAC["kernel_entry"]
        _copy_member(ctx.ipsw_input("mac"), MAC["kernel_entry"], im4p)
        run([ctx.tool("img4"), "-i", str(im4p), "-o", str(mac)])
