"""读取 ramdisk 上 Preboot 的固件路径，只卸载自己挂载的卷。"""
import re
import shlex
from contextlib import contextmanager

from . import log

# active 可能是长哈希。只允许一个目录名，不把文件内容当成路径或命令。
ENTRY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")


def _roots(rd, point):
    base = shlex.quote(point)
    active = rd.sh(f'if [ -f {base}/active ]; then cat {base}/active; fi').strip(b" \t\r\n\0").decode(errors="replace")
    listing = rd.sh(f'cd {base} && for d in *; do if [ -d "$d" ]; then echo "$d"; fi; done')
    names = listing.decode(errors="replace").splitlines()
    if ENTRY.fullmatch(active) and active in names:
        log.log(f"Preboot {point} 使用 active 目录 {active}")
        return [f"{point}/{active}"]
    if active:
        log.warn("Preboot active 未指向现有目录，检查卷内各目录")
    roots = [f"{point}/{name}" for name in names if ENTRY.fullmatch(name)]
    log.log(f"Preboot {point} 顶层目录 {names[:12]!r}")
    return roots


@contextmanager
def preboot_roots(rd, index):
    mounts = rd.sh("/sbin/mount").decode(errors="replace").splitlines()
    prefix = f"/dev/disk0s1s{index} on "
    point = next((line[len(prefix):].split(" (", 1)[0] for line in mounts if line.startswith(prefix)), None)
    owned = point is None
    if owned:
        # /mnt3 保留给 N66 Data B，/mnt7 保留给原机 xART。
        point = next((p for p in ("/mnt5", "/mnt2")
                      if not any(f" on {p} " in line for line in mounts)), None)
        if not point:
            log.die("没有空闲挂载点可供只读挂载 Preboot")
        rd.mount_install_volume(index, point, ro=True)
    try:
        yield _roots(rd, point.rstrip("/"))
    finally:
        if owned:
            rd.umount(point)
