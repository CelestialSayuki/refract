"""Find a device SDK with full Xcode or the repository's local SDKs."""
import os
from pathlib import Path
import re
import subprocess


def xcode_iphoneos_sdk():
    try:
        return subprocess.check_output(
            ["xcrun", "--sdk", "iphoneos", "--show-sdk-path"],
            text=True, stderr=subprocess.PIPE).strip()
    except subprocess.CalledProcessError:
        return None


def iphoneos_sdk():
    sdk = xcode_iphoneos_sdk()
    if sdk:
        return sdk
    root = Path(__file__).resolve().parents[1] / "tools/sdks"
    candidates = [p for p in root.glob("iPhoneOS*.sdk")
                  if (p / "usr/include/stdio.h").is_file()]
    if not candidates:
        raise RuntimeError("找不到 iPhoneOS SDK：请安装 Xcode，或将设备 SDK 放入 tools/sdks/")
    return str(max(candidates, key=lambda p: tuple(map(int, re.findall(r"\d+", p.name)))))


def _iokit_shim(sdk_path):
    """When local iPhoneOS SDK lacks IOKit/libkern headers, expose macOS SDK headers via symlinks."""
    if (Path(sdk_path) / "System/Library/Frameworks/IOKit.framework/Headers/IOKitLib.h").is_file():
        return []
    shim = Path(__file__).resolve().parents[1] / "tools/sdks/iokit-shim"
    links = (
        ("IOKit", "System/Library/Frameworks/IOKit.framework/Headers"),
        ("libkern", "usr/include/libkern"),
    )
    if any(not (shim / name).exists() for name, _ in links):
        macos_sdk = Path(subprocess.check_output(
            ["xcrun", "--sdk", "macosx", "--show-sdk-path"],
            text=True, stderr=subprocess.PIPE).strip())
        shim.mkdir(parents=True, exist_ok=True)
        for name, rel in links:
            link = shim / name
            target = macos_sdk / rel
            if not link.exists() and target.is_dir():
                os.symlink(target, link)
    return ["-isystem", str(shim)] if (shim / "IOKit").exists() else []


def ios_clang_cmd(*extra):
    """Build a clang command targeting iPhoneOS, falling back to tools/sdks/ without full Xcode."""
    sdk = xcode_iphoneos_sdk()
    if sdk:
        return ["xcrun", "--sdk", "iphoneos", "clang", *extra]
    sdk = iphoneos_sdk()
    return ["xcrun", "clang", "-isysroot", sdk, *_iokit_shim(sdk), *extra]
