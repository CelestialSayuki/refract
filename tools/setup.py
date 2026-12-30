#!/usr/bin/env python3
"""Fetch pinned upstream tools for macOS / Linux."""
from pathlib import Path
import argparse
import configparser
import os
import platform
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "tools/host")]

import refract_deps
from fetch_checkra1n import fetch as fetch_checkra1n
from fetch_ios_sdk import fetch as fetch_ios_sdk


def run(*args, cwd=REPO):
    subprocess.run(args, cwd=cwd, check=True)


def sparse_checkout(repo, paths):
    """git >= 2.25 用子命令；更老的 git（如 macOS 自带 2.24）退回 config + info 文件。"""
    try:
        run("git", "sparse-checkout", "set", *paths, cwd=repo)
        return
    except subprocess.CalledProcessError:
        pass
    run("git", "config", "core.sparseCheckout", "true", cwd=repo)
    info = subprocess.check_output(["git", "rev-parse", "--git-path", "info/sparse-checkout"],
                                  cwd=repo, text=True).strip()
    info = repo / info
    info.parent.mkdir(parents=True, exist_ok=True)
    info.write_text("".join(f"/{path}/\n" for path in paths))


def exclude_built(submodule, rules):
    exclude = subprocess.check_output(
        ["git", "rev-parse", "--git-path", "info/exclude"], cwd=submodule, text=True
    ).strip()
    exclude = submodule / exclude
    current = exclude.read_text() if exclude.exists() else ""
    if rules not in current:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(current + "\n" + rules)


def patch_gaster():
    """打上 tools/patches/ 里给 gaster 的补丁（A7 payload 刷缓存，见 tools/UPSTREAM.md）；打过的跳过。
    刚打上时删掉以前编的，后面按新源码重编。返回这次有没有新打。"""
    gaster, fresh = REPO / "tools/gaster", False
    for patch in sorted((REPO / "tools/patches").glob("gaster-*.patch")):
        if subprocess.run(["git", "apply", "--reverse", "--check", str(patch)], cwd=gaster, capture_output=True).returncode == 0:
            continue
        run("git", "apply", str(patch), cwd=gaster)
        fresh = True
    if fresh:
        for built in (gaster / "gaster", *(REPO / "tools/SSHRD_Script" / host / "gaster" for host in ("Darwin", "Linux"))):
            built.unlink(missing_ok=True)
    return fresh


def ensure_linux_gaster():
    """Linux 也从 tools/gaster 源码构建：dualra1n 的预编译版早于 A7 修复。SSHRD 的脚本从自己目录里找它。"""
    gaster = REPO / "tools/gaster"
    built, target = gaster / "gaster", REPO / "tools/SSHRD_Script/Linux/gaster"
    if not built.exists():
        # 上游配方固定 -static，多数发行版没有 libusb 静态库，去掉后照配方执行
        recipe = subprocess.check_output(["make", "-s", "-n", "libusb"], cwd=gaster, text=True)
        run("sh", "-ec", recipe.replace(" -static", ""), cwd=gaster)
        exclude_built(gaster, "/gaster\n")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built, target)


def ensure_donors(checkra1n=True):
    """补齐 donors/ 与 Python 依赖：已存在的跳过。外部工具还没拉下来时先跑完整 setup。
    checkra1n=False：目标用不到 checkra1n（iOS 15 rootless），不下载。"""
    if not (REPO / "tools/dualra1n/binaries").exists():
        return setup(checkra1n)
    if checkra1n:
        fetch_checkra1n()
    # pydeps 是生成物、不入库：标记里的 OS/CPU/Python ABI 或依赖清单变了就重装。
    # 这样 macOS 会装自己的 libcapstone.dylib，而不是沿用 Linux 的 .so。
    refract_deps.ensure_installed()


def setup(checkra1n=True):
    # Install requirements into tools/bin/pydeps first: this is distro-independent
    # (pip --target), so Arch/Debian/Fedora don't need system Python packages.
    print(refract_deps.ensure_installed() or "Python 依赖已就绪")
    modules = configparser.ConfigParser()
    modules.read(REPO / ".gitmodules")
    for name in ("SSHRD_Script", "gaster"):
        run("git", "submodule", "update", "--init", f"tools/{name}")
    patch_gaster()

    # Keep the Darwin tools checkout small; firmware stays in donors/.
    path = "tools/dualra1n"
    dualra1n = REPO / path
    run("git", "submodule", "init", path)
    if not (dualra1n / ".git").exists():
        url = modules['submodule "tools/dualra1n"']["url"]
        run("git", "clone", "--filter=blob:none", "--no-checkout", url, str(dualra1n))
    # 同一棵树要同时支持 macOS 和 Linux，两个平台的预编译工具都检出。
    sparse_checkout(dualra1n, ["binaries/Darwin", "binaries/Linux", "binaries/.licenses"])
    entry = subprocess.check_output(
        ["git", "ls-files", "--stage", path], cwd=REPO, text=True
    )
    commit = entry.split()[1]
    run("git", "fetch", "--depth", "1", "origin", commit, cwd=dualra1n)
    run("git", "checkout", "--detach", commit, cwd=dualra1n)
    run("git", "submodule", "absorbgitdirs", path)

    # sshrd.sh downloads gaster only when this path is missing; that download is unreliable.
    gaster = REPO / "tools/gaster"
    target = REPO / "tools/SSHRD_Script/Darwin/gaster"
    if platform.system() == "Linux":
        from build_apfs_fuse import build as build_apfs_fuse
        from build_ldid import build as build_ldid
        build_apfs_fuse()
        build_ldid()
        ensure_linux_gaster()
        fetch_ios_sdk()

    elif not target.exists():
        run("make", "-C", str(gaster), "macos")
        exclude_built(gaster, "/gaster\n")
        shutil.copy2(gaster / "gaster", target)

    ensure_donors(checkra1n)
    if platform.system() == "Linux":
        print("工具已就绪：tools/SSHRD_Script/、tools/dualra1n/binaries/、donors/")
    else:
        print("工具已就绪：tools/SSHRD_Script/Darwin、tools/dualra1n/binaries/Darwin、donors/")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps-only", action="store_true",
                        help="只安装并校验当前 OS/Python 的 Python 依赖，不拉取工具/donor")
    parser.add_argument("--host-only", action="store_true",
                        help="兼容旧调用；完整 setup 本来就只准备宿主工具")
    args = parser.parse_args(argv)
    if args.deps_only:
        print(refract_deps.ensure_installed() or "依赖已就绪，无需重装")
        return 0
    setup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
