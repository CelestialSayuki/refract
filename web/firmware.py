"""固件与缓存页上半部分：清点 ipsw/，下载、校验、删除 IPSW。缓存在 web/cache.py。

下载和校验各起一个子进程（python3 -m web.firmware get|verify <路径>），排队一次跑一个，不占设备阶段。
"""
import fcntl
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile

from web.paths import REPO
from web.runner import RUNNER

IPSW = os.path.join(REPO, "ipsw")          # 和 core/context.py 的 IPSW_DIR 一致；--demo 时换成临时目录
COMMAND = [sys.executable, "-m", "web.firmware"]
NAME = re.compile(r"^(.+?)_(\d+(?:\.\d+)+)_(\d\d[A-Z]\d+[a-z]?)_Restore\.ipsw$")
PROGRESS = re.compile(r"^\[%\] (\d+)/(\d+) MiB[^|]*\|")


def system_label(key, version):
    return ("macOS " if key.startswith("macos") else "") + version


def _size(path):
    try:
        return os.path.getsize(path) if os.path.isfile(path) else None
    except OSError:
        return None


def describe(name):
    """从苹果的文件名里读系统、版本、机型。"""
    m = NAME.match(name)
    if not m:
        return {"os": "", "version": "", "build": "", "model": name, "family": "other"}
    prefix, version, build = m.groups()
    family = "other"
    if prefix.startswith("iPhone_"):
        os_name, family, model = "iOS", "iPhone", "iPhone " + prefix[7:].replace("_P3", "″ P3") + ("" if "_P3" in prefix else "″")
    elif prefix.startswith("iPad"):
        os_name = "iPadOS" if int(version.split(".")[0]) >= 13 else "iOS"
        family, model = "iPad", prefix.replace("_64bit", " 64-bit" if prefix == "iPad_64bit" else "").replace("TouchID", "Touch ID").replace("_", " ")
    elif prefix.startswith("AppleTV"):
        os_name, model = "tvOS", "Apple TV (" + prefix + ")"
    elif prefix == "UniversalMac":
        os_name, model = "macOS", "Mac"
    else:
        os_name, model = "", prefix
    return {"os": os_name, "version": version, "build": build, "model": model, "family": family}


def _catalog():
    """每台设备的原机固件，和每个系统构建时要读的固件（目标的 source_profiles）。
    只差 Wi-Fi / 蜂窝的机型（J71/J72、J81/J82）固件相同，合成一项。"""
    from core import target
    out = {}
    for dev in target.devices():
        profile = target.device(dev)
        name = profile["name"].removesuffix(" Wi-Fi")
        entry = out.setdefault(name, {"name": name, "native": profile["native"].get("ipsw"), "systems": {}})
        for key, port in target.ports(dev).items():
            sources = [p for p in port.get("source_profiles", {}).values() if p.get("ipsw")]
            names = [p["ipsw"] for p in sources if not p.get("parts")]       # 标了 parts 的没有整包也行，见 ctx.ipsw_open
            system = entry["systems"].setdefault(key, {"label": system_label(key, target.system(key)["os_version"]),
                                                       "experimental": True, "uses": [], "parts": set()})
            system["experimental"] &= bool(port.get("experimental"))     # 同组有一个机型不是实验性就不标
            system["uses"] = list(dict.fromkeys([*system["uses"], *names]))
            system["parts"] |= {p["ipsw"] for p in sources} - set(names)
    return [{**entry, "systems": list(entry["systems"].values())} for entry in out.values()]


_inside = {}          # IPSW 路径 → (大小, mtime, 里面的 dmg 名)


def _dmgs(path):
    stat = os.stat(path)
    key = stat.st_size, stat.st_mtime_ns
    if _inside.get(path, (None,))[0] != key:
        try:
            with zipfile.ZipFile(path) as archive:
                names = {n for n in archive.namelist() if n.endswith(".dmg")}
        except (OSError, zipfile.BadZipFile):
            names = set()
        _inside[path] = key, names
    return _inside[path][1]


def image_source(name):
    """系统镜像是从本地哪个 IPSW 解出来的；那个 IPSW 不在了返回空。"""
    return next((os.path.basename(p) for p in glob.glob(os.path.join(IPSW, "*.ipsw"))
                 if os.path.isfile(p) and name in _dmgs(p)), "")


def _free():
    return shutil.disk_usage(IPSW if os.path.isdir(IPSW) else REPO).free


def listing(_query=None):
    from ports.ipsw_sources import SOURCES
    catalog = _catalog()
    names = {n for d in catalog for s in d["systems"] for n in s["uses"]} | {d["native"] for d in catalog if d["native"]}
    local = glob.glob(os.path.join(IPSW, "*.ipsw")) + glob.glob(os.path.join(IPSW, "*.ipsw.part"))
    names |= {os.path.basename(p).removesuffix(".part") for p in local}
    files = []
    for name in names:
        path, source = os.path.join(IPSW, name), SOURCES.get(name)
        users = []
        for dev in catalog:
            labels = [s["label"] for s in dev["systems"] if name in s["uses"]]
            parts = [s["label"] for s in dev["systems"] if name in s["parts"]]
            if labels or parts or dev["native"] == name:
                users.append({"device": dev["name"], "native": dev["native"] == name, "systems": labels, "parts": parts})
        files.append({"name": name, **describe(name), "size": _size(path), "part": _size(path + ".part"),
                      "total": source["size"] if source else None, "users": users})
    files.sort(key=lambda f: (f["family"], [int(x) for x in f["version"].split(".") if x], f["model"], f["name"]))
    # 一个系统要能构建，除了自己那些，还要原机固件
    systems = [{"device": d["name"], "systems": [
        {"label": s["label"], "experimental": s["experimental"],
         "need": list(dict.fromkeys([*s["uses"], *([d["native"]] if d["native"] else [])]))} for s in d["systems"]]}
        for d in catalog]
    return {"dir": IPSW, "free": _free(), "files": files, "systems": systems, "jobs": JOBS.state()}


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.queue = []          # [(get|verify, 文件名)]
        self.current = None      # {"kind", "name", "done", "total", "note"}
        self.proc = None
        self.results = {}        # 文件名 → {"kind", "error"}
        self.thread = None

    def state(self):
        with self.lock:
            return {"current": self.current and dict(self.current), "queue": [list(j) for j in self.queue],
                    "results": dict(self.results)}

    def names(self):
        with self.lock:
            return {name for _, name in self.queue} | ({self.current["name"]} if self.current else set())

    def add(self, kind, names):
        busy = self.names()
        with self.lock:
            for name in names:
                if name not in busy:
                    self.queue.append((kind, name))
                    self.results.pop(name, None)
            if self.queue and self.thread is None:
                self.thread = threading.Thread(target=self._work, daemon=True)
                self.thread.start()

    def cancel(self, name, discard=False):
        """name 为 None：清空排队、停掉当前的。discard：下了一半的文件一起删。"""
        with self.lock:
            self.queue = [j for j in self.queue if name is not None and j[1] != name]
            if self.current and name in (None, self.current["name"]) and self.proc:
                self.current["cancelled"], self.current["discard"] = True, discard
                self.proc.terminate()

    def _work(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.thread = None
                    return
                kind, name = self.queue.pop(0)
                job = self.current = {"kind": kind, "name": name, "done": 0, "total": 0, "note": ""}
                try:
                    proc = self.proc = subprocess.Popen(
                        [*COMMAND, kind, os.path.join(IPSW, name)], cwd=REPO, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                        env=dict(os.environ, REFRACT_GUI="1"))
                except OSError as exc:
                    self.results[name], self.current = {"kind": kind, "error": str(exc)}, None
                    continue
            error = ""
            for line in proc.stdout:
                bar = PROGRESS.match(line)
                if bar:
                    job["done"], job["total"], job["note"] = int(bar[1]) << 20, int(bar[2]) << 20, ""
                elif line.startswith("[ERROR] "):
                    error = line[8:].strip()
                elif line.strip():
                    job["note"] = re.sub(r"^\[[*!]\]\s*", "", line.strip())
            code = proc.wait()
            part = os.path.join(IPSW, name) + ".part"
            if job.get("discard") and kind == "get" and os.path.lexists(part) and not _downloading(part):
                os.remove(part)
            with self.lock:
                if not job.get("cancelled"):
                    self.results[name] = {"kind": kind, "error": "" if code == 0 else error or job["note"] or f"退出码 {code}"}
                self.current = self.proc = None


JOBS = Jobs()


def get(body):
    from ports.ipsw_sources import SOURCES
    names = [n for n in body.get("names") or [] if n in SOURCES and not os.path.exists(os.path.join(IPSW, n))]
    pending = JOBS.names() | set(names)
    need = sum(SOURCES[n]["size"] - (_size(os.path.join(IPSW, n + ".part")) or 0) for n in pending
               if n in SOURCES and not os.path.exists(os.path.join(IPSW, n)))
    if need > _free():
        return {"ok": False, "reason": "space", "need": need, "free": _free()}
    JOBS.add("get", names)
    return {"ok": True}


def verify(body):
    from ports.ipsw_sources import SOURCES
    name = body.get("name")
    if name not in SOURCES or _size(os.path.join(IPSW, name)) is None:
        raise ValueError("没有这个文件，或没有它的官方校验值")
    JOBS.add("verify", [name])
    return {"ok": True}


def cancel(body):
    JOBS.cancel(None if body.get("all") else body.get("name") or "", bool(body.get("discard")))
    return {"ok": True}


def _downloading(part):
    """别的进程（终端里的 refract.py）是否正在往这个 .part 里下载。"""
    try:
        with open(part, "rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def delete(body):
    name = body.get("name") or ""
    if name != os.path.basename(name) or not name.endswith(".ipsw"):
        raise ValueError("不认识的文件")
    if RUNNER.running():
        return {"ok": False, "reason": "busy"}          # 阶段可能正在读它
    path = os.path.join(IPSW, name)
    if name in JOBS.names() or _downloading(path + ".part"):
        return {"ok": False, "reason": "downloading"}
    for victim in (path, path + ".part"):
        if os.path.lexists(victim):
            os.remove(victim)
    with JOBS.lock:
        JOBS.results.pop(name, None)
    return {"ok": True}


def main(kind, path):
    """子进程：进度和错误按 core/log 的格式打印，父进程解析。"""
    from core import log
    from ports.ipsw_sources import SOURCES
    source = SOURCES[os.path.basename(path)]
    if kind == "get":
        from core import ipsw_download
        ipsw_download.fetch(path, **source)
        return
    digest, done, total = hashlib.sha256(), 0, os.path.getsize(path)
    with open(path, "rb") as stream:
        while chunk := stream.read(8 << 20):
            digest.update(chunk)
            done += len(chunk)
            log.progress("校验", done, total)
    if digest.hexdigest() != source["sha256"]:
        log.die("sha256 与官方的不一致，删掉重新下载")


if __name__ == "__main__":
    main(*sys.argv[1:])
