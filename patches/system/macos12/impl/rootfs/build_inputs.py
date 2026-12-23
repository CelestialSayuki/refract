"""自编程序各层共用：断点 / 构建缓存用的输入摘要，和部署前清掉签名时留下的临时文件。

层里最终的 cdhash 不只由本层源码决定，还取决于共用的改写与签名代码（ios_binary.py）、编译器与 SDK，搬来的程序还取决于
取自哪个系统镜像。摘要里少了哪一样，那一样变了以后 build 就会把新的 cdhash 放进 TrustCache，而 patch-rootfs 按断点
跳过这一层，设备上的旧程序起不来。

不放在 ios_binary.py 里：显卡层（设备层 ipados）的缓存标记按那个文件的全文算，动它会让整层重做。
"""
import functools
import hashlib
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from patches.system.macos12.impl.rootfs import ios_binary

SIDECAR = ".entitlements"          # ios_binary.sign 在二进制旁边写的权限文件，只给 codesign 读


@functools.lru_cache(maxsize=1)
def toolchain():
    """当前选中的 Xcode / 命令行工具的版本；取不到（不是 macOS、没装）固定返回空串。
    不跑 xcrun、clang：它们要写缓存，在沙盒或 sudo 下结果可能不同，会让断点来回变。"""
    if sys.platform != "darwin":
        return ""
    try:
        chosen = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=10).stdout.strip()
        if not chosen:
            return ""
        developer = Path(chosen)
        version = developer.parent / "version.plist"                       # Xcode.app/Contents/version.plist
        if version.is_file():
            return "xcode-" + plistlib.loads(version.read_bytes())["ProductBuildVersion"]
        sdk = json.loads((developer / "SDKs/MacOSX.sdk/SDKSettings.json").read_text())       # 只装了命令行工具
        return "clt-sdk-" + sdk["Version"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, plistlib.InvalidFileException):
        return ""


def digest(*paths, extra=()):
    """本层源码（文件名也算进去，增删改名同样会变）+ 共用签名代码 + 工具链版本 + extra 里的字符串。"""
    h = hashlib.sha256()
    for path in (*map(Path, paths), Path(ios_binary.__file__)):
        h.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    for text in (toolchain(), *extra):
        h.update(b"\0" + text.encode())
    return h.hexdigest()


def rootfs_source(ctx, kind):
    """系统镜像的身份（清单里的 build、镜像名等），给搬来的程序算断点；只读清单，不挂载、不读 IPSW。"""
    kind = ctx.t.get("rootfs_alias", {}).get(kind, kind)
    return f"{kind}=" + json.dumps(ctx.t.get("source_profiles", {}).get(kind, {}), sort_keys=True, default=str)


def sidecars(root):
    """层里签名时留下的权限文件（相对 root）。只认旁边有同名程序的，不碰镜像自带的同后缀文件。"""
    root = Path(root)
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*" + SIDECAR)
                  if p.is_file() and os.path.lexists(str(p)[:-len(SIDECAR)]))


def strip_sidecars(root):
    """权限文件不部署到设备：签完名从层里删掉。"""
    for rel in sidecars(root):
        (Path(root) / rel).unlink()
