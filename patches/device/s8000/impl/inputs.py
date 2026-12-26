"""按 Erase 身份取原始组件，复用缓存前同样检查 BuildManifest 摘要。"""
import hashlib
from pathlib import Path
import plistlib
import tempfile
import zipfile

from core import log


def components_for(archive, profile):
    manifest = plistlib.loads(archive.read("BuildManifest.plist"))
    if (manifest["ProductVersion"], manifest["ProductBuildVersion"]) != (
            profile["os_version"], profile["build"]):
        raise ValueError("系统版本或构建号不匹配")
    if "product" in profile and profile["product"] not in manifest["SupportedProductTypes"]:
        raise ValueError("产品型号不匹配")
    model = profile["model"]
    matches = [entry for entry in manifest["BuildIdentities"]
               if entry["Info"]["DeviceClass"] == model
               and entry["Info"]["RestoreBehavior"] == "Erase"
               and int(entry["ApChipID"], 16) == profile["chip"]
               and int(entry["ApBoardID"], 16) == profile["board"]]
    if len(matches) != 1:
        raise ValueError(f"{model} 应有唯一匹配的 Erase 身份，实际 {len(matches)} 个")
    components = matches[0]["Manifest"]
    selected = {}
    for key, expected in profile["entries"].items():
        name = components[key]["Info"]["Path"]
        if name != expected:
            raise ValueError(f"{model} 的 {key} 路径不匹配，应为 {expected}，实际为 {name}")
        selected[key] = components[key]
        if not archive.getinfo(name).file_size:
            raise ValueError(f"{name} 为空")
    return selected


def copy_digest(source, algorithm, output=None):
    digest = hashlib.new(algorithm)
    for chunk in iter(lambda: source.read(8 << 20), b""):
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    return digest.digest()


def extract(archive, item, dest):
    name = item["Info"]["Path"]
    expected = item["Digest"]
    algorithm = {20: "sha1", 48: "sha384"}[len(expected)]
    if dest.is_file() and dest.stat().st_size == archive.getinfo(name).file_size:
        with dest.open("rb") as source:
            if copy_digest(source, algorithm) == expected:
                return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        tmp = Path(folder) / "component"
        with archive.open(name) as source, tmp.open("wb") as out:
            if copy_digest(source, algorithm, out) != expected:
                raise ValueError(f"{name} 与清单摘要不符")
        tmp.replace(dest)


def generate(ctx, components):
    for profile, picks in components.items():
        try:
            with zipfile.ZipFile(ctx.ipsw_input(profile)) as archive:
                items = components_for(archive, ctx.t["source_profiles"][profile])
                for component, key in picks.items():
                    dest = Path(ctx.derived_root) / ctx.t["derived"][key]
                    log.log(f"核对 {profile} {component} → {dest.name}")
                    extract(archive, items[component], dest)
        except (OSError, zipfile.BadZipFile, KeyError, plistlib.InvalidFileException, ValueError) as exc:
            log.die(f"{profile} 组件准备失败：{exc}")
