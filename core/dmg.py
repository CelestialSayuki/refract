"""宿主上只读挂载 dmg：macOS 用 hdiutil，Linux 用 apfs-fuse。

macOS 上同一个镜像只能挂一次：之前的进程中断或别的会话没卸掉时，hdiutil attach 会直接失败。
这里先查 hdiutil info，把挂在别处（或挂成 noowners）的同一镜像卸掉再挂。

Linux 上 rootfs 流写依赖 APFS 原始 uid/gid、符号链接和透明解压，只能用 apfs-fuse；
7z 只能列出元数据，还原不了 Apple 压缩文件（如 sbin/launchd、usr/lib/dyld）。
"""
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LINUX = sys.platform.startswith("linux")


def _same(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def apfs_fuse_binary():
    """可用的 apfs-fuse 路径：REFRACT_APFS_FUSE、tools/vendor 自带的、PATH 里的。"""
    candidates = [os.environ.get("REFRACT_APFS_FUSE"),
                  REPO / "tools" / "vendor" / "linux" / platform.machine() / "apfs-fuse",
                  shutil.which("apfs-fuse")]
    from . import vendor
    for candidate in filter(None, candidates):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            try:
                vendor.verify(candidate)     # tools/vendor 自带的要和清单一致（以 root 运行）
            except vendor.VendorError as exc:
                raise RuntimeError(str(exc))
            return str(candidate)
    raise RuntimeError("Linux 读取 rootfs DMG 需要 apfs-fuse：运行 tools/setup.py，"
                       "或安装 apfs-fuse / 设置 REFRACT_APFS_FUSE")


def attachments(dmg):
    """dmg 当前的挂载：[(镜像设备, [挂载点…])]。Linux 上不追踪，返回空。"""
    if LINUX:
        return []
    info = subprocess.run(["hdiutil", "info", "-plist"], check=True, capture_output=True).stdout
    found = []
    for image in plistlib.loads(info).get("images", []):
        if not _same(image.get("image-path", ""), dmg):
            continue
        entities = image.get("system-entities", [])
        if entities:
            found.append((entities[0]["dev-entry"],
                          [e["mount-point"] for e in entities if "mount-point" in e]))
    return found


def owners_on(mountpoint):
    """挂载点存在且不是 noowners。apfs-fuse 默认保留 APFS 记录里的属主。

    mount(1) 打印的是内核里登记的真实路径，所以比较前要 realpath：
    ipsw/ 是指向仓库外 ipsw 的软链时，否则永远比不中。
    """
    text = subprocess.run(["mount"], check=True, capture_output=True, text=True).stdout
    target = os.path.realpath(str(mountpoint))
    line = next((l for l in text.splitlines()
                 if " on " in l
                 and os.path.realpath(l.split(" on ", 1)[1].split(" (")[0].strip()) == target), None)
    return line is not None and "noowners" not in line


def reusable(dmg, owners=True):
    """已有的只读挂载点（owners 模式满足要求时），没有则 None。"""
    for _, points in attachments(dmg):
        for point in points:
            if not owners or owners_on(point):
                return point
    return None


def attach(dmg, mountpoint, owners=True, verify=False):
    """把 dmg 只读挂到 mountpoint，返回 rootfs 根目录。

    macOS：已经按要求挂在这里就直接返回，挂在别处的先卸掉。
    Linux：apfs-fuse 把卷放在 mountpoint/root 下。不传 uid=/gid=，否则 tar 会写出错误的属主。
    """
    mountpoint = str(mountpoint)
    os.makedirs(mountpoint, exist_ok=True)
    if LINUX:
        subprocess.run([apfs_fuse_binary(), os.path.abspath(str(dmg)), mountpoint],
                       check=True, capture_output=True)
        root = os.path.join(mountpoint, "root")
        return root if os.path.isdir(root) else mountpoint
    for device, points in attachments(dmg):
        if any(_same(p, mountpoint) for p in points) and (not owners or owners_on(mountpoint)):
            return mountpoint
        print(f"[*] 卸掉残留挂载 {device}（{', '.join(points) or '未挂载'}）", flush=True)
        subprocess.run(["hdiutil", "detach", "-force", device], check=True, capture_output=True)
    cmd = ["hdiutil", "attach", "-readonly", "-nobrowse"]
    if owners:
        cmd += ["-owners", "on"]
    if not verify:
        cmd.append("-noverify")
    subprocess.run(cmd + ["-mountpoint", mountpoint, str(dmg)], check=True, capture_output=True)
    return mountpoint


# 只读源镜像上，这些 Spotlight 守护进程只会读取。强制卸载只会让它们失去访问，不会损坏数据；
# -nobrowse 的卷它们照样会打开，mdutil 也关不掉（unknown indexing state）。
SPOTLIGHT_READERS = frozenset({"mds", "mds_stores", "mdworker", "mdworker_shared", "mdbulkimport"})


def _lsof_commands(output):
    """解析 lsof -Fc 的输出（p<pid> / c<命令名> / f<fd>），返回有打开文件的命令名集合；格式不对返回空集合。"""
    commands = set()
    pending = False
    for line in output.splitlines():
        if line.startswith("p") and line[1:].isdigit() and not pending:
            pending = True
        elif pending and line.startswith("c") and len(line) > 1:
            commands.add(line[1:])
            pending = False
        elif pending or not commands or not line.startswith("f"):
            return set()
    return set() if pending else commands


def _check_idle_readonly_image(mountpoint, source):
    """只允许回收唯一挂载且空闲或仅由 Spotlight 读取的只读来源。"""
    info = subprocess.run(["hdiutil", "info", "-plist"], check=True, capture_output=True)
    images = [im for im in plistlib.loads(info.stdout).get("images", [])
              if _same(im.get("image-path", ""), source)]
    if len(images) != 1 or images[0].get("writeable") is not False:
        raise RuntimeError("无法确认唯一的只读镜像，拒绝强制卸载")
    points = [e["mount-point"] for e in images[0].get("system-entities", []) if "mount-point" in e]
    if len(points) != 1 or not _same(points[0], mountpoint):
        raise RuntimeError("挂载点与源镜像不匹配或有其他挂载，拒绝强制卸载")
    opened = subprocess.run(["/usr/sbin/lsof", "-nP", "+c", "0", "-Fc", "+f", "--", mountpoint],
                            capture_output=True, timeout=10)
    if opened.returncode == 1 and not opened.stdout and not opened.stderr:
        return
    if opened.returncode == 0 and not opened.stderr:
        holders = _lsof_commands(opened.stdout.decode(errors="replace"))
        if holders and holders <= SPOTLIGHT_READERS:
            print(f"[*] 只有 Spotlight（{', '.join(sorted(holders))}）在读取 {mountpoint}，可以强制卸载", flush=True)
            return
    reason = (opened.stderr or opened.stdout).decode(errors="replace").strip()[:240]
    raise RuntimeError(f"镜像仍被占用或无法确认空闲，拒绝强制卸载：{reason or opened.returncode}")


def _verify_detached(mountpoint, source):
    # APFS 卷消失后，磁盘映像设备有时仍在回收中。
    for delay in (0, 0.2, 0.5, 1):
        if delay:
            time.sleep(delay)
        if not os.path.ismount(mountpoint) and (not source or not attachments(source)):
            return
    raise RuntimeError(f"仍有挂载或映像设备残留：{source or mountpoint}")


def detach(mountpoint, *, source=None, retry_busy=False):
    mountpoint = str(mountpoint)
    if not LINUX:
        # mobileassetd 可能暂时占用 Cryptex。不要依赖 hdiutil 特定语言的输出。
        for delay in (0, 1, 2):
            if delay:
                time.sleep(delay)
            try:
                subprocess.run(["hdiutil", "detach", mountpoint], check=True, capture_output=True)
                break
            except subprocess.CalledProcessError as exc:
                if not retry_busy or not source or exc.returncode != 2:
                    raise
        else:
            _check_idle_readonly_image(mountpoint, source)
            subprocess.run(["hdiutil", "detach", "-force", mountpoint], check=True, capture_output=True)
        _verify_detached(mountpoint, source)
        return
    commands = [["umount"]] if os.geteuid() == 0 else []
    commands += [["fusermount3", "-u"], ["fusermount", "-u"], ["umount"]]
    for command in commands:
        if shutil.which(command[0]) and subprocess.run([*command, mountpoint], capture_output=True).returncode == 0:
            _verify_detached(mountpoint, source)
            return
    raise RuntimeError(f"无法卸载 {mountpoint}；可手动运行 fusermount -u")
