"""在线更新：装好的 macOS 开着，经 SSH 把变了的系统文件换成现在代码的版本，不进 ramdisk（refract.py update）。

要写什么不另列清单：照常跑各 rootfs 补丁的 apply，只是把设备会话换成 Recorder，记下它们要写的文件和要跑的命令。
  - deploy_layer / deploy_path 写的文件，以及 `cat > 文件` 写的内容：可以在线比较、替换；
  - 其他命令（挂卷、改权限、搬 Data…）在线不重放。和上次安装时一样就不用管；多了、变了就停下，说明要用 patch-rootfs。
  - data_volume（钥匙包、firmlink、搬 Data）和 set_roles 只能在 ramdisk 里做，不跑；代码变了同样要用 patch-rootfs。

"上次"记在工作目录的 online.json：每个文件的指纹、每个补丁的命令指纹，patch-rootfs 做完时写。以前装的没有这份记录，
有命令的补丁又不是现在的代码装的，就说不准命令变没变：要人核对过再加 --adopt。系统卷上的文件以设备上的实际内容为准；Data 上的
（/Library、/private…）用户可能改过或删掉，只在设备上还是上次那份时才换，否则保留并列出来；上次没装过、设备上也没有的照常新建。

写法：先把全部新文件写到同一个卷的 /.refract-update/<编号>/new，读回核对，再一次换上，旧的留在 old，清单在 list。
换的动作由 tools/refract-online.c 做，可以整个退回（update --rollback）。换之前先在工作目录记下编号（online.pending），
全部做完才删：中途断了，--rollback 退的就是这一次，退完才能再更新。
还能退回的时候，旧文件也要被信任：换之前的启动包 TrustCache 留一份（ROLLBACK_TC），之后每次 build 都并进去（flow._keep_deployed）。
大文件（共享缓存）按 16 KB 块比较，只传变了的块。
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import log, rootread, target

STATE = "online.json"
PENDING = "online.pending"                       # 正在换的那次的编号；换完、记完就删
ROLLBACK_TC = "online.rollback_TC.img4"          # 上一次在线更新之前的启动包 TrustCache
ROOM = ".refract-update"
DATA = "/System/Volumes/Data"
BLOCK = 16384
LARGE = 64 << 20
RAMDISK_FILE = "<SEP 固件>"                       # 要本机票据现做，只在 ramdisk 里写
RAMDISK_ONLY = ("rootfs.data_volume", "rootfs.set_roles")
WRITE = re.compile(r"cat > \"?([^\s\";&|]+)\"?")
MODE = re.compile(r"chmod ([0-7]{3,4}) ")
OWNER = re.compile(r'^/usr/sbin/chown (\d+):(\d+) "([^"]+)" && /bin/chmod ([0-7]+) "\3"$')
READ = r'dd if=/dev/rdisk0s1 bs=\d+ skip=\d+ count=\d+ 2>/dev/null'
QUESTION = re.compile(r'^(test -[a-z] "?/mnt[67]/[^";&|]+"? && echo yes \|\| true|cat "?/mnt[67]/[^";&|]+"?'
                      rf'|{READ}(; {READ})*|/usr/sbin/ioreg [-\w ]+)$')


@dataclass
class Item:
    """一个要写的文件。source：本机路径或字节串；link：符号链接的目标。"""
    source: object
    mode: int
    uid: int = 0
    gid: int = 0
    link: str = None

    def read(self):
        if isinstance(self.source, bytes):
            return self.source
        with open(rootread.readable(self.source), "rb") as f:
            return f.read()

    def size(self):
        return len(self.source) if isinstance(self.source, bytes) else rootread.lstat(self.source).st_size

    def digest(self):
        if self.link is not None:
            return self.link
        if isinstance(self.source, bytes):
            return hashlib.sha256(self.source).hexdigest()
        from .deployed import _sha256
        return _sha256(self.source)

    def print(self):
        """指纹。符号链接不比权限。"""
        if self.link is not None:
            return f"l {self.link}"
        return f"f {self.mode:o} {self.uid} {self.gid} {self.digest()}"


class Recorder:
    """补丁眼里的设备会话：写文件只记下来，只读的提问转给开着的系统，其他命令记指纹。"""

    def __init__(self, ask, data):
        """data：补丁里 Data 的挂载点。"""
        self.ask, self.data, self.items, self.commands = ask, data, {}, []

    def live(self, path):
        """ramdisk 里的挂载路径 → 开机后的路径；不在 System / Data 上的返回 None。"""
        for mount, root in (("/mnt6", ""), (self.data, DATA)):
            if path == mount or path.startswith(mount + "/"):
                return os.path.normpath(root + path[len(mount):] or "/")
        return None

    # 补丁用到的会话接口
    def ensure(self): pass
    def sync(self): pass
    def mount(self, *a, **k): self.commands.append(f"mount {a} {k}")
    def umount(self, *a): pass

    def add(self, path, item):
        where = self.live(path)
        if where is None:
            self.commands.append(f"write {path}")
        else:
            self.items[where] = item

    def deploy_path(self, source, dest, uid=None, gid=None, skip=()):
        if source == RAMDISK_FILE:
            self.commands.append(f"write {source} {dest}")
            return
        source = os.path.abspath(source)
        skip = {os.path.normpath(p) for p in skip}
        if not os.path.isdir(source):
            return self._add_file(source, dest, uid, gid)
        for here, dirs, files in rootread.walk(source):
            for name in [*files, *(d for d in dirs if os.path.islink(os.path.join(here, d)))]:
                path = os.path.join(here, name)
                rel = os.path.normpath(os.path.relpath(path, source))
                if rel not in skip:
                    self._add_file(path, f"{dest}/{rel}", uid, gid)

    def _add_file(self, path, dest, uid, gid):
        s = rootread.lstat(path)
        link = os.readlink(path) if stat.S_ISLNK(s.st_mode) else None
        self.add(dest, Item(path, stat.S_IMODE(s.st_mode), uid or 0, gid or 0, link))

    def deploy_layer(self, root, skip=()):
        self.deploy_path(root, "/mnt6", uid=0, gid=0, skip=skip)

    def build_sep_firmware(self):
        return RAMDISK_FILE

    def sh(self, command, data=None, check=True, timeout=120):
        text = command.strip()
        if data is None and QUESTION.match(text):
            return self.ask(text.replace("/mnt6/", "/").replace(self.data + "/", DATA + "/"))
        owner = OWNER.match(text)
        if owner and self.live(owner[3]) in self.items:
            item = self.items[self.live(owner[3])]
            item.uid, item.gid, item.mode = int(owner[1]), int(owner[2]), int(owner[4], 8)
            return b""
        if data is None and re.match(r'^test -[ug] "', text):       # 上一句的核对：换上以后统一核对
            return b"yes"
        written = WRITE.findall(text) if data is not None else []
        if len(written) == 1 and self.live(written[0]):
            mode = MODE.findall(text)
            self.add(written[0], Item(bytes(data), int(mode[-1], 8) if mode else 0o644))
            return b""
        for mode, path in re.findall(r'chmod ([0-7]{3,4}) "?(/mnt[67]/[^\s";&|]+)', text):
            if self.live(path) in self.items:                # 写完再单独改的权限
                self.items[self.live(path)].mode = int(mode, 8)
        self.commands.append(text + "\0" + hashlib.sha256(data).hexdigest() if data is not None else text)
        return b""


class _Installation:
    """补丁会先要求挂卷；在线时系统本来就挂着。"""
    mounted = ()
    def mount_system(self): pass
    def mount_data(self): pass


class Live:
    """开着的 macOS：root、只认本机密钥，主机密钥按 state/ 里的核对。"""

    def __init__(self, ctx, host, port):
        from patches.system.macos12.rootfs.firstboot import ssh_host_key, ssh_key
        known = Path(ctx.wk("online.known_hosts"))
        public = Path(ssh_host_key() + ".pub").read_text().split()[:2]
        known.write_text(f"[{host}]:{port} {' '.join(public)}\n")
        self.base = ["ssh", "-i", ssh_key(), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR",
                     "-o", f"UserKnownHostsFile={known}", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=15",
                     "-o", "ServerAliveInterval=15", "-p", str(port), f"root@{host}"]
        self.tool = None

    def run(self, command, data=None, timeout=900):
        r = subprocess.run([*self.base, command], input=data, capture_output=True, timeout=timeout)
        if r.returncode:
            log.die(f"设备上的命令失败（{r.returncode}）：{command[:200]}\n{r.stderr.decode(errors='replace')}")
        return r.stdout

    def check(self, ctx):
        """连上的必须是这个系统：机型、系统版本、Data 上的编号标记。"""
        from .slots import DATA_MARKER
        model, version, marker = self.run(
            f"sysctl -n hw.model; sw_vers -buildVersion; cat {DATA}{DATA_MARKER} 2>/dev/null; true").decode().split("\n")[:3]
        device = ctx.t["device"]                         # macOS 的 hw.model 是产品号（iPad5,3），ramdisk 里是板号（J81AP）
        if model.strip().lower() not in {str(device.get(k)).lower() for k in ("model", "product")}:
            log.die(f"连上的是 {model}，这个系统装在 {device['name']} 上")
        if version != ctx.t["build"]:
            log.die(f"设备上是 {version}，现在的代码装的是 {ctx.t['build']}：换系统版本要重装")
        if marker.strip() and marker.strip() != ctx.slot["id"]:
            log.die(f"设备上开着的是 {marker.strip()}，不是 {ctx.slot['id']}")

    def install_tool(self, ctx):
        binary = ctx.wk("refract-online")
        subprocess.run(["clang", "-O2", "-arch", "arm64", "-mcpu=apple-a8", "-mmacosx-version-min=12.0",
                        os.path.join(target.REPO, "tools", "refract-online.c"), "-o", binary], check=True)
        subprocess.run(["codesign", "-f", "-s", "-", binary], check=True, capture_output=True)
        self.tool = f"{DATA}/{ROOM}/refract-online"
        self.run(f"umask 077; mkdir -p {DATA}/{ROOM} && cat > {self.tool}.n && chmod 700 {self.tool}.n && mv -f {self.tool}.n {self.tool}",
                 Path(binary).read_bytes())

    def prints(self, paths):
        """设备上这些路径的指纹（格式同 Item.print）；没有的是 None。"""
        paths = list(paths)
        if not paths:
            return {}
        out = self.run(f"{self.tool} hash", b"".join(p.encode() + b"\0" for p in paths)).split(b"\0")[:-1]
        if len(out) != len(paths):
            log.die(f"设备只答了 {len(out)} / {len(paths)} 个文件")
        found = {}
        for path, line in zip(paths, out):
            kind, *rest = line.decode(errors="surrogateescape").split(" ", 5)
            if kind == "-":
                found[path] = None
            elif kind == "f":
                found[path] = f"f {rest[0]} {rest[1]} {rest[2]} {rest[4]}"
            else:
                found[path] = f"{kind} {rest[4]}"
        return found


def record(ctx, selection, ask):
    """跑一遍选中的 rootfs 补丁：({路径: Item}, {补丁: 命令指纹列表})。后写的盖掉先写的。"""
    from .patch import code_digest
    items, commands = {}, {}
    saved = ctx._ssh, ctx.installation
    try:
        ctx.installation = _Installation()
        for p in selection["rootfs"]:
            if p.role not in ("overlay", "finalize"):
                continue
            if p.id in RAMDISK_ONLY:
                commands[p.id] = [f"code {code_digest(p)}"]
                continue
            ctx._ssh = recorder = Recorder(ask, ctx.data_mount)
            p.apply(ctx)
            items.update(recorder.items)
            commands[p.id] = [hashlib.sha256(c.encode()).hexdigest()[:16] + " " + c.split("\0")[0][:160].replace("\n", " ")
                              for c in recorder.commands]
    finally:
        ctx._ssh, ctx.installation = saved
    return items, commands


def firmlinked(ctx):
    """内容在 Data 卷上的目录。"""
    text = (Path(ctx.mount_userland()) / "usr/share/firmlinks").read_text()
    return [line.split("\t")[0] for line in text.splitlines() if line.startswith("/") and "\t" in line]


def on_data(path, links):
    return path.startswith(DATA + "/") or any(path == d or path.startswith(d + "/") for d in links)


@dataclass
class Plan:
    change: dict        # {路径: (动作, Item 或 None)}
    kept: list          # 用户改过、不动的
    ramdisk: list       # 命令变了、要用 patch-rootfs 的补丁
    prints: dict        # 现在代码的指纹
    commands: dict


def stock(root, path):
    """底包（系统自带）里的这个文件，没有就是 None。"""
    source = os.path.join(root, path.lstrip("/"))
    try:
        s = rootread.lstat(source)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(s.st_mode):
        return Item(source, stat.S_IMODE(s.st_mode), s.st_uid, s.st_gid, os.readlink(source))
    return Item(source, stat.S_IMODE(s.st_mode), s.st_uid, s.st_gid) if stat.S_ISREG(s.st_mode) else None


def plan(items, commands, before, present, links, original=lambda path: None):
    """before：上次的 {files, commands}，没有是 None。present：设备上的指纹。original：系统自带的那份（见 stock）。"""
    old = (before or {}).get("files", {})
    prints = {path: item.print() for path, item in items.items()}
    change, kept = {}, []
    for path, want in sorted(prints.items()):
        now = present.get(path)
        if now == want:
            continue
        new = now is None and path not in old                # 上次没装过，设备上也没有：不是用户删的
        if on_data(path, links) and not new and (path not in old or now != old[path]):
            if old.get(path) != want:                        # 和上次装的一样就没有新东西可换，不用提
                kept.append(path)
            continue
        if now is not None and now[0] not in "fl":
            log.die(f"{path} 在设备上不是文件")
        change[path] = ("replace" if now is not None else "create", items[path])
    for path in sorted(old.keys() - prints.keys()):
        if present.get(path) == old[path]:                  # 我们不再写它：系统自带的换回原版，自己加的才删
            item = original(path)
            if item is None:
                change[path] = ("delete", None)
            elif item.print() != old[path]:
                change[path] = ("replace", item)
        elif present.get(path) is not None:
            kept.append(path)
    ramdisk = [] if before is None else sorted(          # 去掉、关掉的补丁跑过命令的也算：在线撤不回
        p for p in commands.keys() | before["commands"].keys() if commands.get(p, []) != before["commands"].get(p, []))
    return Plan(change, kept, ramdisk, prints, commands)


def delta(live_, path, item, new):
    """大文件：设备上克隆旧的，只传变了的块。返回传了多少字节。"""
    old = live_.run(f"{live_.tool} blocks {shlex.quote(path)} {BLOCK}")
    size, sent = item.size(), 0
    process = subprocess.Popen([*live_.base, f"{live_.tool} patch {shlex.quote(path)} {shlex.quote(new)} {size}"],
                               stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    with open(rootread.readable(item.source), "rb") as f:
        index = 0
        while block := f.read(BLOCK):
            if hashlib.sha256(block).digest()[:16] != old[16 * index:16 * index + 16]:
                process.stdin.write(struct.pack("<QI", index * BLOCK, len(block)) + block)
                sent += len(block)
            index += 1
    process.stdin.close()
    if process.wait():
        log.die(f"{path} 没传完：{process.stderr.read().decode(errors='replace')}")
    return sent


def stage(live_, change, links, number):
    """新文件全部写到设备上并读回核对。返回清单的路径。"""
    rows, files, checks, sent = [], {}, {}, 0
    for n, (path, (action, item)) in enumerate(change.items()):
        room = f"{DATA if on_data(path, links) else ''}/{ROOM}/{number}"
        new, old = f"{room}/new/{n}", f"{room}/old/{n}"
        if "\t" in path or "\n" in path:
            log.die(f"路径里有制表符或换行：{path!r}")
        rows.append(f"{action}\t{path}\t{new}\t{old}\n")
        if item:
            files[new] = (path, action, item)
            checks[new] = item.print()
    rooms = " ".join(f"{root}/{ROOM}/{number}/{d}" for root in ("", DATA) for d in ("new", "old"))
    live_.run(f"umask 077; mkdir -p {rooms}")
    parents = sorted({os.path.dirname(path) for path, action, _ in files.values() if action == "create"})
    small = {}
    for new, (path, action, item) in files.items():
        if item.link is None and action == "replace" and item.size() >= LARGE:
            sent += delta(live_, path, item, new)
        else:
            small[new] = item
    if small:
        sent += _send(live_, small)
    fix = "".join(f"chown -h {i.uid}:{i.gid} {n}\n" + ("" if i.link is not None else f"chmod {i.mode:o} {n}\n")
                  for n, (_, _, i) in files.items())
    live_.run("set -e; /bin/sh -s", fix.encode())
    wrong = [files[new][0] for new, now in live_.prints(checks).items() if now != checks[new]]
    if wrong:
        log.die("写到设备上的内容核对不上，没有替换任何文件：\n  " + "\n  ".join(wrong[:20]))
    listing = f"{DATA}/{ROOM}/{number}/list"
    live_.run("set -e; umask 022; " + "".join(f"mkdir -p {shlex.quote(p)}; " for p in parents) + f"cat > {listing}", "".join(rows).encode())
    log.log(f"新文件已写到设备上并核对，传了 {sent / 1e6:.1f} MB")
    return listing


def _send(live_, small):
    """小文件打成一个 tar 流：成员名就是设备上的路径。"""
    import io
    import tarfile
    process = subprocess.Popen([*live_.base, "/usr/bin/tar -xpPf - -C /"], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    total = 0
    with tarfile.open(fileobj=process.stdin, mode="w|", format=tarfile.PAX_FORMAT) as archive:
        for new, item in small.items():
            info = tarfile.TarInfo(new)
            info.mode, info.mtime = 0o600, int(time.time())
            if item.link is not None:
                info.type, info.linkname = tarfile.SYMTYPE, item.link
                archive.addfile(info)
                continue
            data = item.read()
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            total += len(data)
    process.stdin.close()
    if process.wait():
        log.die("文件没传完：" + process.stderr.read().decode(errors="replace"))
    return total


def prune(live_, number):
    """只留 number 这次的旧文件：再早的退不回去了，共享缓存一份就 3 GB。"""
    if not re.fullmatch(r"\d{8}-\d{6}", number):
        raise ValueError(number)
    live_.run("".join(f"cd {root}/{ROOM} && for d in [0-9]*-[0-9]*; do [ -d \"$d\" ] && [ \"$d\" != {number} ] && rm -rf \"./$d\"; done; "
                      for root in ("", DATA)) + "true")


class writable:
    """系统卷平时只读：换文件时改成可写，完了改回去（改不回去只提醒，重启后照样只读）。"""

    def __init__(self, live_):
        self.live = live_

    def __enter__(self):
        self.was = self.live.run("/sbin/mount").decode().splitlines()[0]
        if "read-only" in self.was:
            self.live.run("/sbin/mount -uw /")

    def __exit__(self, *_):
        if "read-only" in self.was:
            subprocess.run([*self.live.base, "sync; /sbin/mount -ur / 2>/dev/null || true"], capture_output=True)


def load(ctx):
    path = Path(ctx.wk(STATE))
    return json.loads(path.read_text()) if path.is_file() else None


def save(ctx, p, number=None):
    path = Path(ctx.wk(STATE))
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(dict(files=p.prints, commands=p.commands, last=number), ensure_ascii=False, indent=0, sort_keys=True))
    os.replace(temporary, path)


def pending(ctx):
    """上次在线更新断在中间时，它的编号。"""
    path = Path(ctx.wk(PENDING))
    return path.read_text().strip() if path.is_file() else None


def begin(ctx, number):
    """换第一个文件之前：记下编号，留一份现在的 TrustCache（里面有所有旧文件）。"""
    current = Path(ctx.wk("boot_TC.img4"))
    if current.is_file():
        temporary = Path(ctx.wk(ROLLBACK_TC + ".tmp"))
        shutil.copyfile(current, temporary)
        os.replace(temporary, ctx.wk(ROLLBACK_TC))
    Path(ctx.wk(PENDING)).write_text(number + "\n")


def finish(ctx, flow, selection, p, number):
    """全部换好并核对过：记账，最后才去掉"正在换"。"""
    save(ctx, p, number)
    flow.mark_updated(selection["rootfs"])
    Path(ctx.wk(PENDING)).unlink(missing_ok=True)


def forget(ctx):
    """patch-rootfs 改过设备：以前的记录都不算数了，在线更新也不能再退回。"""
    for name in (STATE, PENDING, ROLLBACK_TC):
        Path(ctx.wk(name)).unlink(missing_ok=True)


def update(ctx, selection, host, port, go, adopt=False):
    """refract.py update：比较；go 时换上。"""
    from .flow import Flow
    flow = Flow(ctx, selection)
    if go and pending(ctx):
        log.die(f"上次在线更新（{pending(ctx)}）断在中间：先 update --rollback 退回，再更新")
    live_ = Live(ctx, host, port)
    live_.check(ctx)
    live_.install_tool(ctx)
    log.log("算出现在的代码要装的文件…")
    items, commands = record(ctx, selection, live_.run)
    before, links = load(ctx), firmlinked(ctx)
    log.log(f"和设备上的比较（{len(items)} 个文件）…")
    old = (before or {}).get("files", {})
    p = plan(items, commands, before, live_.prints(sorted(items.keys() | old.keys())), links,
             lambda path: stock(ctx.mount_userland(), path))
    show(p, before)
    if p.ramdisk:
        log.die("上面这些补丁有不能在线做的改动：要用 patch-rootfs（进 ramdisk，Data 保留）")
    unknown = [] if before else sorted(q.id for q in selection["rootfs"] if commands.get(q.id) and not flow.current(q))
    if unknown and not adopt:
        log.warn("没有上次的记录，这些补丁有只能在 ramdisk 里做的步骤，又不是现在的代码装的：" + "、".join(unknown))
    if not go:
        log.log("只比较，没有改动设备。换上：加 --yes")
        return p
    if unknown and not adopt:
        log.die("说不准那些步骤变没变。重跑一次 patch-rootfs 最稳妥；核对过代码确实没变，加 --adopt")
    if not p.change:
        flow.mark_updated(selection["rootfs"])
        save(ctx, p, (before or {}).get("last"))
        log.log("设备上已经是最新的")
        return p
    number = time.strftime("%Y%m%d-%H%M%S")
    with writable(live_):
        listing = stage(live_, p.change, links, number)
        begin(ctx, number)
        live_.run(f"{live_.tool} commit {listing}")
        now = live_.prints(p.change)
        wrong = [path for path, (_, item) in p.change.items() if now[path] != (item.print() if item else None)]
        if wrong:
            live_.run(f"{live_.tool} rollback {listing}")
            Path(ctx.wk(PENDING)).unlink()
            log.die("换上之后核对不上，已全部退回：\n  " + "\n  ".join(wrong[:20]))
        finish(ctx, flow, selection, p, number)
        prune(live_, number)                                 # 记完账才删更早的：断在前面还退得回去
    if os.path.isfile(ctx.wk("boot_TC.img4")):               # 启动包随时认得设备上的文件和退回用的旧文件，不等下次 build
        flow._refresh_components(["TC"])
    log.log(f"换好 {len(p.change)} 个文件，旧的留在设备的 /{ROOM}/{number}。新打开的程序马上用新文件；"
            "共享缓存和一直开着的服务要重启后才用上，重启前先 build")
    return p


def show(p, before):
    names = {"replace": "换", "create": "新增", "delete": "删除"}
    for path, (action, item) in p.change.items():
        log.log(f"  {names[action]} {path}" + (f"（{item.size() / 1e6:.1f} MB）" if item and item.link is None and item.size() > 1e6 else ""))
    log.log(f"要改 {len(p.change)} 个文件")
    for path in p.kept:
        log.warn(f"保留设备上的 {path}（改过，或不知道上次装的是什么）")
    for name in p.ramdisk:
        if name not in p.commands:
            log.warn(f"{name} 不再选用，它以前在 ramdisk 里跑过的命令要重跑 patch-rootfs 才能撤回")
            continue
        old = {c.split(" ")[0] for c in before["commands"].get(name, [])}
        log.warn(f"{name} 要在 ramdisk 里重跑：" + "；".join(c for c in p.commands[name] if c.split(" ")[0] not in old)[:400])


def rollback(ctx, selection, host, port):
    """退回上一次在线更新；有断在中间的，退的是那一次。"""
    before = load(ctx)
    last, broken = (before or {}).get("last"), pending(ctx)
    number = broken or last
    if not number:
        log.die("没有可以退回的在线更新")
    live_ = Live(ctx, host, port)
    live_.check(ctx)
    live_.install_tool(ctx)
    with writable(live_):
        done = live_.run(f"{live_.tool} rollback {DATA}/{ROOM}/{number}/list").decode().strip()
    if number == last:                                       # 记过账的：记录和断点都不对了。没记账的，记录本来就是退回后的样子
        Path(ctx.wk(STATE)).unlink()
        from .flow import Flow
        Flow(ctx, selection).mark_updated([], stale=selection["rootfs"])
    Path(ctx.wk(PENDING)).unlink(missing_ok=True)
    log.log(f"已退回 {done} 个文件。重启前先 build")
    if not Path(ctx.wk(ROLLBACK_TC)).is_file():
        log.warn("没有那次更新之前的 TrustCache：更新后 build 过的话，旧文件可能不被信任，重启前先 patch-rootfs")


def remember(ctx, selection, session):
    """patch-rootfs 做完时（System、Data 还挂着）记下装了什么，以后在线更新拿它比。"""
    forget(ctx)
    def ask(command):
        return session.sh(command.replace(DATA + "/", ctx.data_mount + "/") if DATA + "/" in command else
                          re.sub(r'((?:test -[a-z]|cat) "?)/', r"\1/mnt6/", command))
    items, commands = record(ctx, selection, ask)
    save(ctx, Plan({}, [], [], {path: item.print() for path, item in items.items()}, commands))
