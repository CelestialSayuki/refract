"""关于：当前版本、支持的设备、本机环境。只读本机，不联网。"""
import os
import platform
import re
import subprocess

from web.firmware import system_label
from web.paths import REPO

HOME = "https://github.com/CelestialSayuki/refract"


def _git(*args):
    try:
        out = subprocess.run(["git", "--no-optional-locks", "-C", REPO, *args], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.rstrip("\n") if out.returncode == 0 else None


def _repo_url():
    """origin 是 GitHub 时用它（fork 的链接指向自己的仓库）。只取 owner/repo，地址里带的账号、令牌不外露。"""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", _git("remote", "get-url", "origin") or "")
    return f"https://github.com/{m[1]}/{m[2]}" if m else HOME


def _release():
    """发布版本号，取仓库根的 VERSION 文件。"""
    try:
        with open(os.path.join(REPO, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _version():
    """不是 git 检出（下载的压缩包，或套在别的仓库里）时返回 None。"""
    top = _git("rev-parse", "--show-toplevel")
    if not top or os.path.realpath(top) != os.path.realpath(REPO):
        return None
    out = _git("log", "-1", "--date=short", "--format=%h%x09%ad%x09%s")
    if not out:
        return None
    head = dict(zip(("hash", "date", "subject"), out.split("\t", 2)))
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    # 领先 / 落后是和上次 fetch 到的远端比，这里不联网
    counts = (_git("rev-list", "--left-right", "--count", "HEAD...@{upstream}") or "").split()
    status = _git("status", "--porcelain", "--ignore-submodules")
    url = _repo_url()
    return {**head, "branch": "" if branch == "HEAD" else branch,
            "ahead": int(counts[0]) if counts else None, "behind": int(counts[1]) if counts else None,
            "dirty": len(status.splitlines()) if status is not None else None,
            "link": f"{url}/commit/{head['hash']}" if counts and counts[0] == "0" else ""}    # 没推上去的链接打不开


def _devices():
    from core import target
    out = []
    for dev in target.devices():
        systems = []
        for key, port in target.ports(dev).items():
            systems.append({"label": system_label(key, target.system(key)["os_version"]),
                            "experimental": bool(port.get("experimental"))})
        profile = target.device(dev)
        stock = re.search(r"_(\d+(?:\.\d+)+)_\d\d[A-Z]\d", profile["native"].get("ipsw", ""))     # 版本号在 build 号前面
        out.append({"name": profile["name"], "code": dev.upper(),
                    "native": stock[1] if stock else "", "systems": systems})
    return out


def _host():
    if platform.system() == "Darwin":
        os_name = "macOS " + platform.mac_ver()[0]
    else:
        try:
            os_name = platform.freedesktop_os_release()["PRETTY_NAME"]
        except (OSError, KeyError):
            os_name = f"{platform.system()} {platform.release()}"
    return {"os": os_name, "python": platform.python_version()}


def _contributors():
    out = _git("shortlog", "-sn", "--no-merges", "HEAD")
    return [line.split("\t", 1)[1] for line in (out or "").splitlines() if "\t" in line]


def info(_query=None):
    url = _repo_url()
    version = _version()
    return {"release": _release(), "version": version, "devices": _devices(), "host": _host(),
            "contributors": _contributors() if version else [],
            "links": {"github": url, "issues": f"{url}/issues", "docs": f"{url}#readme"}}
