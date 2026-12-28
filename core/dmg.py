"""宿主上只读挂载 dmg：macOS 用 hdiutil，Linux 用 apfs-fuse。

macOS 上同一个镜像只能挂一次：之前的进程中断或别的会话没卸掉时，hdiutil attach 会直接失败。
这里先查 hdiutil info，把挂在别处（或挂成 noowners）的同一镜像卸掉再挂。

Linux 上 rootfs 流写依赖 APFS 原始 uid/gid、符号链接和透明解压，只能用 apfs-fuse；
7z 只能列出元数据，还原不了 Apple 压缩文件（如 sbin/launchd、usr/lib/dyld）。
"""
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LINUX = sys.platform.startswith("linux")
_LINUX_LOCK = threading.Lock()


def _same(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def apfs_fuse_binary():
    """可用的 apfs-fuse 路径：REFRACT_APFS_FUSE、tools/host/vendor 自带的、PATH 里的。"""
    candidates = [os.environ.get("REFRACT_APFS_FUSE"),
                  REPO / "tools" / "host" / "vendor" / "linux" / platform.machine() / "apfs-fuse",
                  shutil.which("apfs-fuse")]
    from . import vendor
    for candidate in filter(None, candidates):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            try:
                vendor.verify(candidate)     # tools/host/vendor 自带的要和清单一致（以 root 运行）
            except vendor.VendorError as exc:
                raise RuntimeError(str(exc))
            return str(candidate)
    raise RuntimeError("Linux 读取 rootfs DMG 需要 apfs-fuse：运行 tools/setup.py，"
                       "或安装 apfs-fuse / 设置 REFRACT_APFS_FUSE")


def _info():
    info = subprocess.run(["hdiutil", "info", "-plist"], check=True, capture_output=True).stdout
    return plistlib.loads(info).get("images", [])


def images():
    """所有已挂的镜像：[(镜像路径, [挂载点…])]。"""
    return [(i.get("image-path", ""), [e["mount-point"] for e in i.get("system-entities", []) if "mount-point" in e])
            for i in _info()]


def attachments(dmg):
    """dmg 当前的挂载：[(镜像设备, [挂载点…])]。Linux 上不追踪，返回空。"""
    if LINUX:
        return []
    found = []
    for image in _info():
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
    if LINUX:
        return _linux_options(mountpoint) is not None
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


def _linux_root(mountpoint):
    """apfs-fuse 把卷内容放在挂载点下的 root/。"""
    root = os.path.join(mountpoint, "root")
    return root if os.path.isdir(root) else mountpoint


def _linux_options(mountpoint):
    """该挂载点的挂载选项集合；没挂返回 None。空格等在 /proc/self/mounts 里写成 \\040 这样的八进制。"""
    target = os.path.realpath(str(mountpoint))
    found = None
    with open("/proc/self/mounts", encoding="utf-8", errors="surrogateescape") as stream:
        for line in stream:
            fields = line.split(" ")
            point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[1])
            if point == target:
                found = set(fields[3].split(","))
    return found


def _linux_mounted(mountpoint):
    """mountpoint 上已有可读的 apfs-fuse 挂载。进程被杀留下的死挂载（ENOTCONN）卸掉后按没挂处理。"""
    target = os.path.realpath(mountpoint)
    if _linux_options(target) is None:
        return False
    try:
        os.listdir(target)
        return True
    except OSError:
        detach(target)
        return False


def attach(dmg, mountpoint, owners=True, verify=False):
    """把 dmg 只读挂到 mountpoint，返回 rootfs 根目录。

    macOS：已经按要求挂在这里就直接返回，挂在别处的先卸掉。
    Linux：apfs-fuse 把卷放在 mountpoint/root 下，返回的是这个目录，调用方不能直接用 mountpoint。
    不传 uid=/gid=，否则 tar 会写出错误的属主。挂载点由调用方按镜像取名，已挂着就复用。
    """
    mountpoint = str(mountpoint)
    if LINUX:
        with _LINUX_LOCK:            # 安装时 rootfs 与内核构建两个线程可能同时要同一个镜像
            if not _linux_mounted(mountpoint):
                os.makedirs(mountpoint, exist_ok=True)
                result = subprocess.run([apfs_fuse_binary(), os.path.abspath(str(dmg)), mountpoint],
                                        capture_output=True, text=True)
                if result.returncode:
                    raise RuntimeError(f"apfs-fuse 挂载 {dmg} 失败：{(result.stderr or result.stdout).strip()[-400:]}")
            return _linux_root(mountpoint)
    os.makedirs(mountpoint, exist_ok=True)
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


def detach(mountpoint):
    mountpoint = str(mountpoint)
    if not LINUX:
        subprocess.run(["hdiutil", "detach", mountpoint], check=True, capture_output=True)
        return
    commands = [["umount"]] if os.geteuid() == 0 else []
    commands += [["fusermount3", "-u"], ["fusermount", "-u"], ["umount"]]
    for command in commands:
        if shutil.which(command[0]) and subprocess.run([*command, mountpoint], capture_output=True).returncode == 0:
            return
    raise RuntimeError(f"无法卸载 {mountpoint}；可手动运行 fusermount -u")
