"""离线读本地 IPSW。只从同一条 BuildIdentity 选系统镜像，不猜 DMG 名称。"""
from contextlib import contextmanager
import hashlib
from pathlib import Path, PurePosixPath
import plistlib
import shutil
import tempfile
import zipfile

from core import dmg

IMAGES = {"os": "OS", "cryptex_os": "Cryptex1,SystemOS", "cryptex_app": "Cryptex1,AppOS"}


def _member(archive, name):
    if (not isinstance(name, str) or not name or "\\" in name or
            PurePosixPath(name).is_absolute() or ".." in name.split("/") or
            PurePosixPath(name).as_posix() != name):
        raise ValueError(f"Invalid IPSW entry {name!r}")
    hits = [i for i in archive.infolist() if i.filename == name]
    if len(hits) != 1 or hits[0].is_dir() or not hits[0].file_size:
        raise ValueError(f"Expected one nonempty IPSW entry for {name}")
    return hits[0]


def _identity(manifest, profile):
    for key, field in (("ProductBuildVersion", "build"), ("ProductVersion", "os_version")):
        if manifest.get(key) != profile[field]:
            raise ValueError(f"{key} must be {profile[field]}, got {manifest.get(key)!r}")
    products = manifest.get("SupportedProductTypes")
    if not isinstance(products, list) or profile["product"] not in products:
        raise ValueError(f"IPSW does not list {profile['product']}")
    board = profile["model"].lower() + "ap"
    candidates = []
    for row in manifest["BuildIdentities"]:
        info = row["Info"]
        if info.get("DeviceClass", "").lower() != board:
            continue
        parts = row["Manifest"]
        paths = {key: parts[part]["Info"]["Path"] for key, part in IMAGES.items() if part in parts}
        if "os" in paths:
            candidates.append((info.get("RestoreBehavior") == "Erase", paths))
    if not candidates:
        raise ValueError(f"No OS image for board {board}")
    # 同一板号可能有更新和抹除两个条目。只看其系统文件，绝不执行恢复操作。
    selected = [paths for erase, paths in candidates if erase] or [paths for _, paths in candidates]
    if any(paths != selected[0] for paths in selected[1:]):
        raise ValueError(f"Conflicting system images for {board}")
    return selected[0]


def image_index(archive, profile):
    entry = _member(archive, "BuildManifest.plist")
    if entry.file_size > 32 << 20:
        raise ValueError("Oversized BuildManifest.plist")
    manifest = plistlib.loads(archive.read(entry))
    try:
        paths = _identity(manifest, profile)
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid BuildManifest.plist structure ({exc})") from exc
    result = {}
    for role, path in paths.items():
        item = _member(archive, path)
        with archive.open(item) as f:
            wrapped = f.read(4) == b"AEA1"
        result[role] = {"path": path, "bytes": item.file_size, "aea": wrapped or path.lower().endswith(".aea")}
    return result


@contextmanager
def verified(directory, profile):
    """同一个只读文件句柄上校验、解析、取文件。"""
    path = directory / profile["ipsw"]
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(8 << 20), b""):
            digest.update(chunk)
        if digest.hexdigest() != profile["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {path.name}")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            yield archive, image_index(archive, profile)


@contextmanager
def os_root(archive, images, parent):
    """只读挂载本次单独提取的普通 OS 镜像。卸载失败时绝不递归删除挂载目录。"""
    image = images["os"]
    if image["aea"]:
        raise ValueError("AEA-wrapped OS image. Use --roots with already readable system folders.")
    if shutil.disk_usage(parent).free < image["bytes"]:
        raise ValueError(f"Insufficient space for {image['path']} in {parent}")
    work = Path(tempfile.mkdtemp(prefix=".refract-", dir=parent))
    path, point = work / "os.dmg", work / "mnt"
    attached = False
    try:
        with archive.open(image["path"]) as src, path.open("xb") as out:
            shutil.copyfileobj(src, out, 8 << 20)
        root = dmg.attach(path, point, owners=False)
        attached = True
        yield Path(root)
    finally:
        if attached:
            try:
                dmg.detach(point)
            except Exception as exc:
                raise RuntimeError(f"Unable to unmount {point}. Temporary files kept at {work}. {exc}") from exc
        if point.exists():
            point.rmdir()
        path.unlink(missing_ok=True)
        work.rmdir()
