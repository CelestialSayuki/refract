#!/usr/bin/env python3
"""Linux 上交叉编译设备端小程序用的 iPhoneOS SDK（头文件与 .tbd），放到 tools/bin/。"""
import hashlib
import os
from pathlib import Path
import shutil
import tarfile

from fetch_checkra1n import download, ssl_context

REPO = Path(__file__).resolve().parents[2]
NAME = "iPhoneOS16.5.sdk"
URL = f"https://github.com/theos/sdks/releases/download/master-146e41f/{NAME}.tar.xz"
SHA256 = "5e0fd3f01266cce4ce012d4a99b38eb56578fca40d09edc81cd83dee958202fb"
DEST = REPO / "tools/bin" / NAME


def fetch():
    """返回 SDK 目录，没有就下载；REFRACT_IOS_SDK 可指定别的目录。"""
    if chosen := os.environ.get("REFRACT_IOS_SDK"):
        return Path(chosen)
    if DEST.is_dir():
        return DEST
    print(f"下载 {NAME}…", flush=True)
    partial = DEST.with_name(NAME + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    archive = partial / "sdk.tar.xz"
    download(URL, archive, ssl_context(), f"手动下载后解压到 {DEST.parent}，得到 {DEST}")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise SystemExit(f"{NAME} 的 SHA-256 不匹配：{URL}")
    with tarfile.open(archive) as tar:
        tar.extractall(partial)
    (partial / NAME).rename(DEST)
    shutil.rmtree(partial)
    return DEST


if __name__ == "__main__":
    print(fetch())
