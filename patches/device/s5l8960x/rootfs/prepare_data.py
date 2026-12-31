"""仅为 prepare 生成本地机型配置。没有 Patch 类，不参加安装补丁选择。"""
import plistlib
from pathlib import Path

from patches.shared.rootfs import jetsam

VERSION = "System/Library/CoreServices/SystemVersion.plist"
TOOLBOX = "System/Library/Frameworks/MediaToolbox.framework"
EXPERIENCE = "System/Library/PrivateFrameworks/MediaExperience.framework"
# 参考 ios16 的机型文件布局。只在新版存在对应目录时采用它的目录结构。
MEDIA = {
    TOOLBOX: ("CameraRollValidator.plist", "MediaValidator.plist", "PassthroughTrimValidator.plist"),
    EXPERIENCE: ("SystemSoundMaximumVolume.plist", "SystemSoundVolumeAdjustment.plist"),
}


def _path(root, relative):
    current = root
    for part in Path(relative).parts:
        if part in ("..", "/") or "\\" in part:
            raise ValueError(f"Invalid name {relative}")
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Symlink in model data {relative}")
    return current


def _read(root, relative):
    path = _path(root, relative)
    if not path.is_file() or not 0 < path.stat().st_size <= 16 << 20:
        raise ValueError(f"Missing or invalid file {path}")
    data = path.read_bytes()
    if relative.endswith(".plist"):
        try:
            plistlib.loads(data)
        except Exception as exc:
            raise ValueError(f"Invalid plist {path}") from exc
    return data


def _check(root, profile):
    info = plistlib.loads(_read(root, VERSION))
    if (not isinstance(info, dict) or info.get("ProductBuildVersion") != profile["build"]
            or info.get("ProductVersion") != profile["os_version"]):
        raise ValueError(f"Expected {profile['os_version']} ({profile['build']}) at {root}")


def _match_name(root, directory, model):
    """文件名里的 J71b 有大小写差异。不从另一机型的文件夹取。"""
    parent = _path(root, directory)
    if not parent.is_dir():
        return None
    matches = [p.name for p in parent.iterdir() if p.name.lower() == model.lower()]
    if len(matches) > 1:
        raise ValueError(f"Ambiguous model data {directory}/{model}")
    return f"{directory}/{matches[0]}" if matches else None


def compose(profile, native, donor):
    """返回 {相对路径: (来源, 内容)} 和缺失项。只接受明确列出的数据文件。"""
    native, donor = native.resolve(strict=True), donor.resolve(strict=True)
    _check(native, profile["native"])
    _check(donor, profile["donor"])
    model, base = profile["native"]["model"], profile["donor"]["model"]
    path = jetsam.PLIST.format(model)
    basepath = Path(jetsam.PLIST.format(base))
    basefile = _match_name(donor, basepath.parent.as_posix(), basepath.name)
    if not basefile:
        raise ValueError(f"Missing donor table {basepath}")
    old = plistlib.loads(_read(native, path))
    new = plistlib.loads(_read(donor, basefile))
    try:
        if not isinstance(new["Version4"]["System"], dict) or not isinstance(new["Version4"]["PListDevice"], dict):
            raise ValueError("Incomplete donor jetsam table")
        table = jetsam.compose(old, new)
    except (TypeError, KeyError, AttributeError, ValueError) as exc:
        raise ValueError(f"Unsupported jetsam table for {model} and {base} ({exc})") from exc
    files = {path: ("merged", plistlib.dumps(table, fmt=plistlib.FMT_BINARY))}
    missing = []

    def copy(root, src, dest):
        if not _path(root, src).exists():
            missing.append(src)
            return
        if dest in files:
            raise ValueError(f"Duplicate model data {dest}")
        files[dest] = ("native" if root == native else "donor", _read(root, src))

    touch = f"usr/share/firmware/multitouch/{model}.mtprops"
    copy(native, touch, touch)
    thermal = "System/Library/ThermalMonitor"
    reference = _match_name(donor, thermal, f"{base}AP-Info.plist")
    if reference:
        copy(native, f"System/Library/Watchdog/ThermalMonitor.bundle/{model}AP.bundle/Info.plist",
             f"{thermal}/{model}AP-Info.plist")
    else:
        missing.append(f"{thermal}/{base}AP-Info.plist")

    for folder, own in MEDIA.items():
        reference = _match_name(donor, folder, base)
        if not reference:
            missing.append(f"{folder}/{base}")
            continue
        dest = f"{folder}/{model}"
        for item in sorted(_path(donor, reference).iterdir()):
            if item.suffix == ".plist" and item.name.casefold() not in {n.casefold() for n in own}:
                copy(donor, f"{reference}/{item.name}", f"{dest}/{item.name}")
        # 扬声器音量和编解码能力只能取原机值。缺失时明确报告。
        for name in own:
            copy(native, f"{TOOLBOX}/{model}/{name}", f"{dest}/{name}")
    return files, missing
