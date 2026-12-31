"""每个 rootfs 补丁写过哪些系统文件（断点目录里的 <补丁 id>.files）：重跑时只写变了的。

同一个文件几个补丁都写时，只记在最后写它的补丁名下。前面的补丁重跑，不碰后面已完成的补丁写过的文件；
后面的补丁也要重跑的话照常写，再由它写回去。写之前先把要写的从记录里去掉，中途断开，下次会接着写。
"""
import hashlib
import json
import os
import stat
from pathlib import Path

from . import log, rootread

SUFFIX = ".files"


def _sha256(path):
    digest = hashlib.sha256()
    with open(rootread.readable(path), "rb") as f:
        while chunk := f.read(4 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def scan(root):
    """目录里每一项（相对路径）的指纹：类型、权限、内容。不看修改时间。"""
    out = {}
    for here, dirs, files in rootread.walk(root):
        for name in [".", *dirs, *files] if here == root else [*dirs, *files]:
            path = os.path.join(here, name)
            mode = rootread.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                value = "link:" + os.readlink(path)
            elif stat.S_ISDIR(mode):
                value = f"dir:{stat.S_IMODE(mode):o}"
            else:
                value = f"{stat.S_IMODE(mode):o}:{_sha256(path)}"
            out[os.path.normpath(os.path.relpath(path, root))] = value
    return out


class Deployed:
    """一个补丁这次运行的写入。fresh：设备上没有它写过的（没有断点），全部写。
    owned：后面已完成的补丁写过的文件，用到时才算。"""

    def __init__(self, directory, patch, fresh=False, owned=lambda: ()):
        self.directory, self.patch, self.owned = Path(directory), patch, owned
        self.old = {} if fresh else self.load(directory, patch) or {}
        self.now = {}

    @staticmethod
    def load(directory, patch):
        """补丁的写入记录；没有记录返回 None。"""
        path = Path(directory) / (patch + SUFFIX)
        return json.loads(path.read_text()) if path.is_file() else None

    @classmethod
    def in_image(cls, directory, patch, root):
        """root 这一层已随系统镜像写进去：替补丁记下，轮到它时只写之后变了的。"""
        cls._save(Path(directory) / (patch + SUFFIX), scan(root))
        (Path(directory) / patch).write_text("in-image")

    @staticmethod
    def _save(path, files):
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(files, ensure_ascii=False, sort_keys=True))
        os.replace(temporary, path)

    def write(self, root, send, skip=()):
        """root 对应系统卷根。send(skip) 负责写，skip 是不用写的相对路径。"""
        files = scan(root)
        # 目录各补丁都有，不分归属
        owned = {p for p in self.owned() if not files.get(p, "dir:").startswith("dir:")} | set(skip)
        mine = {p: value for p, value in files.items() if p not in owned}
        pending = {p for p, value in mine.items() if self.old.get(p) != value}
        self.now.update(mine)
        self._save(self.directory / (self.patch + SUFFIX),
                   {p: value for p, value in self.now.items() if p not in pending})
        self._disown({p for p in pending if not files[p].startswith("dir:")})
        if self.old:
            changed = sum(not files[p].startswith("dir:") for p in pending)
            log.log(f"  只写变了的 {changed} 个文件（共 {sum(not v.startswith('dir:') for v in files.values())} 个）")
        if pending:
            send(set(files) - pending)
        self.old.update(mine)
        self._save(self.directory / (self.patch + SUFFIX), self.now)

    def _disown(self, paths):
        for record in self.directory.glob("*" + SUFFIX):
            if record.name == self.patch + SUFFIX:
                continue
            files = json.loads(record.read_text())
            if paths & files.keys():
                self._save(record, {p: value for p, value in files.items() if p not in paths})

    def finish(self):
        """这次没按层写过的，旧记录作废。"""
        if not self.now:
            (self.directory / (self.patch + SUFFIX)).unlink(missing_ok=True)
