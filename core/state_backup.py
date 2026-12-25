"""写设备前后备份 state/<设备>/。

IM4M、系统与分区记录、donor 快照、原版 LLB 都只在 state/ 里有一份；覆盖 s1 之后 donor 快照抓不回来。
第一次写设备之前打一个包（before），这次运行的写入都成功后再打一个（after）。

- 放在 backup/state/<设备>/（.gitignore 已忽略 /backup/），REFRACT_STATE_BACKUP_DIR 可改到别处（如另一块盘）。
- 只读 state/，从不改动或删除它。sshramdisk 能重新生成，不备份。
- 包里第一项是清单（每个文件的大小、sha256）。写完重读整个包逐项核对，对得上才改成正式文件名。
- 内容和最近一个完好的包相同就不再打包。
- 保留最近 KEEP 个；最近一个带 donor 快照的包即使更旧也留着。
- 写之前备份失败就停下（BackupError → 退出），写完之后失败只警告。
"""
import hashlib
import io
import json
import os
import re
import shutil
import stat
import tarfile
import time

from . import log, target

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR_ENV = "REFRACT_STATE_BACKUP_DIR"
KEEP = 10
MANIFEST = "backup-manifest.json"
SKIP_TOP = ("sshramdisk",)             # state/<设备>/ 下能重新生成的
SPACE_MARGIN = 64 << 20
_NAME = re.compile(r"^state-\d{8}-\d{6}(-\d+)?-(before|after)\.tar\.gz$")

_started = False        # 这个进程已经做过写前备份


class BackupError(RuntimeError):
    pass


def before():
    """第一次写设备之前调用；同一进程里再调用不重复备份。失败就停下，不让写入开始。"""
    global _started
    if _started:
        return
    try:
        _backup("before")
    except (BackupError, OSError, tarfile.TarError) as exc:
        log.die(f"写设备之前备份 state/ 失败，已停下，设备没有改动：{exc}\n"
                f"备份目录 {backup_dir()}，可用环境变量 {DIR_ENV} 改到别处")
    _started = True


def after():
    """写设备成功、记录也更新之后调用；这次运行没写过设备就什么都不做。失败只警告：设备已经写完，停下没有意义。"""
    global _started
    if not _started:
        return
    _started = False
    try:
        _backup("after")
    except (BackupError, OSError, tarfile.TarError) as exc:
        log.warn(f"写完设备后备份 state/ 失败（写入本身已完成），请手动复制一份 state/：{exc}")


def backup_dir():
    root = os.environ.get(DIR_ENV) or os.path.join(REPO, "backup", "state")
    return os.path.join(os.path.abspath(root), target.current())


def _backup(label):
    source, dest = target.state_dir(), backup_dir()
    path = create(source, dest, label)
    if path:
        try:
            prune(dest)
        except OSError as exc:
            log.warn(f"清理旧的 state/ 备份失败：{exc}")
    return path


# ---------------------------------------------------------------- 打包

def _inside(path, parent):
    path, parent = os.path.realpath(path), os.path.realpath(parent)
    return path == parent or path.startswith(parent + os.sep)


def _raise(exc):
    raise exc


def scan(source):
    """{相对路径: 条目}。目录、普通文件、软链接；管道、套接字之类不收。读不了的直接抛 OSError，不漏掉。"""
    entries = {}
    for current, dirs, files in os.walk(source, onerror=_raise):
        if current == source:
            dirs[:] = [d for d in dirs if d not in SKIP_TOP]
        for name in dirs + files:
            path = os.path.join(current, name)
            rel = os.path.relpath(path, source).replace(os.sep, "/")
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                entries[rel] = {"type": "link", "target": os.readlink(path)}
            elif stat.S_ISDIR(info.st_mode):
                entries[rel] = {"type": "dir"}
            elif stat.S_ISREG(info.st_mode):
                with open(path, "rb") as stream:
                    entries[rel] = {"type": "file", "size": info.st_size, "sha256": _sha256(stream)}
    return entries


def _sha256(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1 << 20), b""):
        digest.update(chunk)
    return digest.hexdigest()


def create(source, dest, label):
    """打包 source 到 dest，返回包的路径；内容和最近一个完好的包相同时返回那个包，source 是空的返回 None。"""
    source = os.path.realpath(source)
    if _inside(dest, source):
        raise BackupError(f"备份目录 {dest} 在 {source} 里面，换个位置")
    entries = scan(source)
    if not any(entry["type"] == "file" for entry in entries.values()):
        return None
    existing = backups(dest)
    if existing and read_manifest(existing[-1]) == entries and verify(existing[-1], entries):
        log.log(f"state/ 和最近的备份相同，不重复备份：{existing[-1]}")
        return existing[-1]

    _make_dirs(dest)
    need = sum(entry.get("size", 0) for entry in entries.values()) + SPACE_MARGIN
    free = shutil.disk_usage(dest).free
    if free < need:
        raise BackupError(f"磁盘空间不足：需要 {need >> 20} MiB，{dest} 只剩 {free >> 20} MiB")
    path = _new_name(dest, label)
    partial = path + ".partial"
    fd = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            _write(stream, source, entries)
            stream.flush()
            os.fsync(stream.fileno())
        if not verify(partial, entries):
            raise BackupError("备份核对不上（打包时 state/ 被改过，或写入出错），请重试")
        _give_back(partial)
        os.rename(partial, path)
    except BaseException:
        if os.path.lexists(partial):
            os.remove(partial)
        raise
    log.log(f"state/ 已备份并核对：{path}")
    return path


def _write(stream, source, entries):
    with tarfile.open(fileobj=stream, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
        data = json.dumps(entries, ensure_ascii=False, sort_keys=True).encode()
        info = tarfile.TarInfo(MANIFEST)
        info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
        tar.addfile(info, io.BytesIO(data))
        for rel, entry in entries.items():
            path = os.path.join(source, *rel.split("/"))
            info = tar.gettarinfo(path, arcname="state/" + rel)
            if entry["type"] != "file":
                tar.addfile(info)
                continue
            info.type, info.linkname, info.size = tarfile.REGTYPE, "", entry["size"]    # 硬链接也存完整内容
            with open(path, "rb") as content:
                tar.addfile(info, content)


# ---------------------------------------------------------------- 核对与清理

def read_manifest(path):
    """包里的清单；读不出来（坏包）返回 None。清单是第一项，不用解开整个包。"""
    try:
        with tarfile.open(path, "r:gz") as tar:
            first = tar.next()
            return json.load(tar.extractfile(first)) if first and first.name == MANIFEST else None
    except (OSError, EOFError, ValueError, tarfile.TarError):
        return None


def verify(path, entries):
    """重读整个包，内容和 entries 完全一致才返回 True。"""
    found = {}
    try:
        with tarfile.open(path, "r:gz") as tar:
            for info in tar:
                if info.name == MANIFEST:
                    continue
                rel = info.name[len("state/"):]
                if info.issym():
                    found[rel] = {"type": "link", "target": info.linkname}
                elif info.isdir():
                    found[rel] = {"type": "dir"}
                else:
                    found[rel] = {"type": "file", "size": info.size, "sha256": _sha256(tar.extractfile(info))}
    except (OSError, EOFError, tarfile.TarError):
        return False
    return found == entries


def backups(dest):
    """dest 里的正式备份，旧的在前。别的文件（用户自己放的、没写完的）不算。"""
    if not os.path.isdir(dest):
        return []
    names = [name for name in os.listdir(dest) if _NAME.match(name)]
    paths = [os.path.join(dest, name) for name in names]
    return sorted(paths, key=lambda p: (os.stat(p).st_mtime_ns, p))


def _has_donors(path):
    return any("donors" in rel.split("/") and entry["type"] == "file"
               for rel, entry in (read_manifest(path) or {}).items())


def prune(dest):
    """只留最近 KEEP 个；它们都不带 donor 快照时，再留最近一个带的。"""
    paths = backups(dest)
    old, recent = paths[:-KEEP], paths[-KEEP:]
    if old and not any(map(_has_donors, recent)):
        keep = next((path for path in reversed(old) if _has_donors(path)), None)
        old = [path for path in old if path != keep]
    for path in old:
        os.remove(path)


# ---------------------------------------------------------------- 名字、权限、属主

def _new_name(dest, label):
    stamp, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while True:
        path = os.path.join(dest, f"state-{stamp}{'' if n == 1 else f'-{n}'}-{label}.tar.gz")
        if not os.path.lexists(path) and not os.path.lexists(path + ".partial"):
            return path
        n += 1


def _make_dirs(path):
    """缺的目录逐级建成 0700；已有的不改权限。"""
    if os.path.isdir(path):
        return
    _make_dirs(os.path.dirname(path))
    os.mkdir(path, 0o700)
    _give_back(path)


def _give_back(path):
    """经 sudo 运行时把属主还给调用 sudo 的用户（备份目录可能在仓库外，refract.py 退出时的统一处理管不到）。"""
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if uid and gid and hasattr(os, "geteuid") and os.geteuid() == 0:
        os.chown(path, int(uid), int(gid))
