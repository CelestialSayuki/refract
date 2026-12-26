"""以普通用户身份完整读取 dmg 里的系统文件（不需要 sudo）。

镜像按 -owners on 挂载时属主和权限都看得到，但仅限 root 的几十项（master.passwd、sudo 本体、0700 目录…）读不了。
真碰到时，把镜像克隆一份（APFS clonefile，不占空间）按 noowners 再挂一次，内容从那里读；属主仍取自原挂载。
连属主自己都没有读权限的（visudo 是 0111）在克隆上补读权限：写入只落在影子文件里，原镜像不变。
进不去的目录里面的条目看不到属主，按所在目录的属主算；占位文件 .file 一律归 root（已在 macOS 12.6 镜像上以 root 逐个核对）。
"""
import atexit
import ctypes
import os
import stat
import subprocess
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from . import dmg

_LOCK = threading.Lock()
_TWINS = {}          # 原挂载点 → noowners 挂载点
_MODES = {}          # 在克隆上补过读权限的路径 → 原权限


def _mounted_image(path):
    """path 所在的 (镜像, 挂载点)；不在 dmg 里返回 None。"""
    path = os.path.realpath(path)
    points = [(image, os.path.realpath(p)) for image, ps in dmg.images() for p in ps]
    hits = [(image, p) for image, p in points if path == p or path.startswith(p + "/")]
    return max(hits, key=lambda hit: len(hit[1]), default=None)


def _attach_twin(image):
    clone = f"{image}.noowners-{os.getpid()}"
    if ctypes.CDLL(None, use_errno=True).clonefile(os.fsencode(image), os.fsencode(clone), 0):
        raise PermissionError(f"无法克隆 {image}（{os.strerror(ctypes.get_errno())}）：ipsw/ 要放在 APFS 卷上，或改用 sudo 运行")
    point = tempfile.mkdtemp(prefix="refract-noowners-")
    shadow = point + ".shadow"

    def drop():
        subprocess.run(["hdiutil", "detach", "-force", point], capture_output=True)
        for leftover in (clone, shadow):
            if os.path.exists(leftover):
                os.unlink(leftover)
        if os.path.isdir(point) and not os.path.ismount(point):
            os.rmdir(point)
    atexit.register(drop)
    subprocess.run(["hdiutil", "attach", "-shadow", shadow, "-nobrowse", "-noverify", "-owners", "off",
                    "-mountpoint", point, clone], check=True, capture_output=True)
    return point


def _twin(path):
    with _LOCK:
        real = os.path.realpath(os.path.dirname(path)) + "/" + os.path.basename(path)
        for point, twin in _TWINS.items():
            if real == point or real.startswith(point + "/"):
                return twin + real[len(point):]
        found = None if dmg.LINUX else _mounted_image(os.path.dirname(path))
        if not found:
            raise PermissionError(f"读不了 {path}：不在 dmg 挂载里，请检查它的属主（之前用 sudo 跑过？）")
        _TWINS[found[1]] = _attach_twin(found[0])
        return _TWINS[found[1]] + real[len(found[1]):]


def denied(path):
    """当前用户读不了 path（符号链接只看所在目录进不进得去）。"""
    try:
        mode = os.lstat(path).st_mode
    except PermissionError:
        return True
    return not stat.S_ISLNK(mode) and not os.access(path, os.R_OK | (os.X_OK if stat.S_ISDIR(mode) else 0))


def readable(path):
    """能读到同样内容的路径：读得了就是它自己。"""
    path = os.fspath(path)
    if not denied(path):
        return path
    twin = _twin(path)
    mode = os.lstat(twin).st_mode
    want = stat.S_IRUSR | (stat.S_IXUSR if stat.S_ISDIR(mode) else 0)
    if not stat.S_ISLNK(mode) and mode & want != want:
        _MODES.setdefault(twin, mode)
        os.chmod(twin, stat.S_IMODE(mode) | want)
    return twin


def lstat(path):
    path = os.fspath(path)
    try:
        return os.lstat(path)
    except PermissionError:
        twin = _twin(path)
        st = os.lstat(twin)
        owner = lstat(os.path.dirname(path))
        uid, gid = (0, 0) if os.path.basename(path) == ".file" else (owner.st_uid, owner.st_gid)
        return SimpleNamespace(st_mode=_MODES.get(twin, st.st_mode), st_uid=uid, st_gid=gid, st_size=st.st_size, st_nlink=st.st_nlink,
                               st_flags=st.st_flags, st_mtime=st.st_mtime, st_mtime_ns=st.st_mtime_ns)


def walk(top):
    """同 os.walk，但进不去的目录也列出内容（排在最后），其他错误直接报出来，不静默漏掉。"""
    top, closed = os.fspath(top), []

    def failed(exc):
        if not isinstance(exc, PermissionError):
            raise exc
        closed.append(exc.filename)
    yield from os.walk(top, onerror=failed)
    for directory in closed:
        base = readable(directory)
        for here, dirs, files in os.walk(base):
            yield directory + here[len(base):], dirs, files


def require_owner_access():
    """写系统卷要原样带上属主。macOS 上普通用户就够；Linux（apfs-fuse）没有第二份挂载可用，仍要 root。"""
    if dmg.LINUX and os.geteuid() != 0:
        from . import log
        log.die("Linux 上写系统需要 root：请用 sudo 运行该阶段")


def add_to_tar(archive, root, rel, uid=None, gid=None):
    """把一个普通用户读不了的条目写进 tarfile（保留属主、权限、时间）。"""
    path = Path(root) / rel
    st = lstat(path)
    info = archive.gettarinfo(readable(path), arcname=rel)
    info.type, info.linkname = (b"0", "") if stat.S_ISREG(st.st_mode) else (info.type, info.linkname)
    info.mode, info.mtime = stat.S_IMODE(st.st_mode), int(st.st_mtime)
    info.uid, info.gid = st.st_uid if uid is None else uid, st.st_gid if gid is None else gid
    info.uname = info.gname = ""
    if info.isreg():
        info.size = st.st_size
        with open(readable(path), "rb") as stream:
            archive.addfile(info, stream)
    else:
        archive.addfile(info)
