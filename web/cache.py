"""固件与缓存页下半部分：清点 ipsw/cache、build、state，分成必须留的、可以清理的、不是 Refract 生成的。

删除只收 listing() 给出过的 id，路径不从页面来。"""
import glob
import json
import os
import re
import shutil
import subprocess

from web import firmware
from web.paths import REPO
from web.runner import RUNNER

ROOT = REPO              # --demo 时换成临时目录
# ipsw/cache/derived 里由构建自己生成的：按系统、按机型的目录和搬驱动的中间结果
DERIVED = re.compile(r"^(epitaxy|firmware|steps|words-.*\.bin|ios\d+-.+|(j72|j81|j96|n56|n61|t7000)-.+)$")
PACKAGES = ("cydia", "ios15-rootless")


def _size(path):
    """目录按里面的文件加起来；不跟软链，也不进挂载着的镜像。"""
    if not os.path.isdir(path) or os.path.islink(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0
    total = 0
    try:
        with os.scandir(path) as entries:
            for e in entries:
                if e.is_dir(follow_symlinks=False):
                    total += 0 if os.path.ismount(e.path) else _size(e.path)
                else:
                    total += e.stat(follow_symlinks=False).st_size
    except OSError:
        pass
    return total


def _children(*parts):
    base = os.path.join(ROOT, *parts)
    return sorted(os.path.join(base, n) for n in os.listdir(base) if n != ".DS_Store") if os.path.isdir(base) else []


def _recorded(base):
    """这台设备记录里的系统（每一代都算，刷机前作废的不算）。"""
    found = set()
    for path in glob.glob(os.path.join(base, "volumes.json")) + glob.glob(os.path.join(base, "*", "*", "volumes.json")):
        if os.path.relpath(path, base).split(os.sep)[0] != "stale":
            try:
                with open(path) as f:
                    found |= set(json.load(f).get("systems", {}))
            except (OSError, ValueError):
                pass
    return found


def _collect():
    """[(组, 种类, 名字, [路径…])]"""
    from core import target
    # 最新的那份串口日志可能还在写，留着
    out, logs, systems = [], sorted(_children("state", "serial"), key=os.path.getmtime)[:-1], set()
    for base in _children("state"):
        dev = os.path.basename(base)
        if dev not in target.devices():
            continue
        name = target.device(dev)["name"]
        systems |= _recorded(base)
        keep = []
        for path in _children("state", dev):
            item = os.path.basename(path)
            if item == "sshramdisk":
                out.append(("clean", "ramdisk", name, [path]))
            elif item == "stale":
                out.append(("clean", "stale", name, [path]))
            elif os.path.isfile(path) and ".log" in item:
                logs.append(path)
            else:
                keep.append(path)
        out.append(("keep", "state", name, keep))

    leftover = []
    for path in _children("build"):
        if os.path.basename(path) != "systems":
            leftover.append(path)
    for path in _children("build", "systems"):
        sid = os.path.basename(path)
        if sid in systems:
            out.append(("keep", "boot", sid, [path]))
        else:
            leftover.append(path)

    derived = []
    for path in _children("ipsw", "cache", "derived"):
        known = DERIVED.match(os.path.basename(path))
        derived.append(path) if known else out.append(("other", "other", "", [path]))
    for path in _children("ipsw", "cache"):
        item = os.path.basename(path)
        if item.endswith((".dmg", ".dmg.part")) and os.path.isfile(path):
            out.append(("clean", "image", item, [path]))
        elif item != "derived" and item not in PACKAGES:
            out.append(("other", "other", "", [path]))
    out += [("clean", "derived", "", derived), ("clean", "build", "", leftover), ("clean", "logs", "", logs),
            ("clean", "packages", "", [p for p in _children("ipsw", "cache") if os.path.basename(p) in PACKAGES])]
    return [row for row in out if row[3]]


def _items():
    rows = []
    for group, kind, name, paths in _collect():
        rel = [os.path.relpath(p, ROOT) for p in paths]
        rows.append({"id": ":".join((kind, name or (rel[0] if kind == "other" else ""))), "group": group, "kind": kind,
                     "name": name, "path": rel[0] if len(rel) == 1 else os.path.commonpath(rel) + "/",
                     "size": sum(map(_size, paths)), "paths": paths})
    return sorted((r for r in rows if r["size"]), key=lambda r: -r["size"])


def listing(_query=None):
    items = [{k: v for k, v in r.items() if k != "paths"} for r in _items()]
    for r in items:
        if r["kind"] == "image":
            r["from"] = firmware.image_source(r["name"].removesuffix(".part"))
    return {"items": items}


def _unmount(paths):
    """要删的镜像还挂着、或目录里有挂载点时先卸掉；卸不掉返回 False。"""
    from core import dmg
    real = [os.path.realpath(p) for p in paths]
    inside = lambda p: any(os.path.realpath(p) == r or os.path.realpath(p).startswith(r + os.sep) for r in real)
    if dmg.LINUX:
        with open("/proc/mounts") as f:
            return not any(inside(line.split()[1].replace("\\040", " ")) for line in f)
    for image, points in dmg.images():
        if inside(image) or any(map(inside, points)):
            for point in points:
                if subprocess.run(["hdiutil", "detach", point], capture_output=True).returncode:
                    return False
    return True


def delete(body):
    row = next((r for r in _items() if r["id"] == body.get("id")), None)
    if row is None or row["group"] == "keep":
        raise ValueError("没有这一项，或不能删")
    if RUNNER.running():
        return {"ok": False, "reason": "busy"}          # 阶段可能正在读它
    if not _unmount(row["paths"]):
        return {"ok": False, "reason": "mounted"}
    for path in row["paths"]:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)
    return {"ok": True}
