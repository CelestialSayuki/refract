# -*- coding: utf-8 -*-
"""Compile the small arm64 iOS helpers used by rootfs patches.

On macOS this keeps the original Xcode invocation (`xcrun` + iPhoneOS SDK).
On Linux it cross-compiles with clang/ld64.lld against the pinned iPhoneOS SDK
that ``tools/host/fetch_ios_sdk.py`` puts in ``tools/bin``.
"""
import functools
from pathlib import Path
import shutil
import sys

from . import host_deps, log
from .tools import run

REPO = Path(__file__).resolve().parents[1]


def _clang():
    found = shutil.which("clang")
    if not found:
        log.die("缺少 clang：请先安装 clang（Linux 上还需 ld64.lld）")
    return found


def freestanding_clang():
    """Compiler command for freestanding arm64-apple-macos* objects.

    macOS keeps the original ``xcrun clang`` invocation; Linux uses the
    detected clang directly, so kernel patches never require Xcode.
    """
    return ["xcrun", "clang"] if sys.platform == "darwin" else [_clang()]


@functools.cache
def ios_sdk():
    if sys.platform != "darwin":
        sys.path.insert(0, str(REPO / "tools" / "host"))
        from fetch_ios_sdk import fetch
        return str(fetch())
    result = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"])
    sdk = (result.stdout or b"").decode(errors="replace").strip()
    if not sdk:
        log.die("xcrun 未返回 iPhoneOS SDK 路径")
    return sdk


def install_name_tool():
    if sys.platform == "darwin":
        return ["xcrun", "install_name_tool"]
    found = host_deps.find("llvm-install-name-tool")
    if not found:
        log.die("缺少 llvm-install-name-tool：请先安装 llvm")
    return [found]


@functools.cache
def classic_fixups():
    """不用 chained fixups 的链接参数。Xcode 12 及更早的 ld64（macOS 10.15 只能装到 12.4）不认识这个参数，它们给 arm64 本来就用老格式。"""
    if sys.platform != "darwin":
        return ("-Wl,-no_fixup_chains",)
    # 不带 --sdk iphoneos：只装了 Command Line Tools 的主机没有这个 SDK，探测会误判
    probe = run(["xcrun", "ld", "-no_fixup_chains"], check=False)
    return () if b"unknown option" in probe.stderr else ("-Wl,-no_fixup_chains",)


def build_macho(source, output, min_version="12.0", optimize="-O2", cflags=(), frameworks=(), dylib=None):
    """Build ``source`` as an arm64 iOS Mach-O at ``output``.

    ``dylib`` is the install name when building a library.
    """
    cflags = [*(("-dynamiclib", "-install_name", dylib) if dylib else ()), *cflags]
    source = Path(source)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    platform = ["-arch", "arm64"] if sys.platform == "darwin" else ["-target", f"arm64-apple-ios{min_version}", "-fuse-ld=lld"]
    cmd = [_clang(), *platform, "-isysroot", ios_sdk(),
           f"-miphoneos-version-min={min_version}", optimize,
           *(a for f in frameworks for a in ("-framework", f)), *cflags,
           str(source), "-o", str(output)]
    run(cmd)
    return str(output)
