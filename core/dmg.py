"""宿主上只读挂载 dmg。

同一个镜像只能挂一次：之前的进程中断或别的会话没卸掉时，hdiutil attach 会直接失败。
这里先查 hdiutil info，把挂在别处（或挂成 noowners）的同一镜像卸掉再挂。
"""
import os
import plistlib
import subprocess


def _same(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def attachments(dmg):
    """dmg 当前的挂载：[(镜像设备, [挂载点…])]。"""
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
    """挂载点存在且不是 noowners。"""
    text = subprocess.run(["/sbin/mount"], check=True, capture_output=True, text=True).stdout
    line = next((l for l in text.splitlines() if f" on {mountpoint} " in l), None)
    return line is not None and "noowners" not in line


def reusable(dmg, owners=True):
    """已有的只读挂载点（owners 模式满足要求时），没有则 None。"""
    for _, points in attachments(dmg):
        for point in points:
            if not owners or owners_on(point):
                return point
    return None


def attach(dmg, mountpoint, owners=True, verify=False):
    """把 dmg 只读挂到 mountpoint；已经按要求挂在这里就直接返回，挂在别处的先卸掉。"""
    mountpoint = str(mountpoint)
    for device, points in attachments(dmg):
        if any(_same(p, mountpoint) for p in points) and (not owners or owners_on(mountpoint)):
            return mountpoint
        print(f"[*] 卸掉残留挂载 {device}（{', '.join(points) or '未挂载'}）", flush=True)
        subprocess.run(["hdiutil", "detach", "-force", device], check=True, capture_output=True)
    os.makedirs(mountpoint, exist_ok=True)
    cmd = ["hdiutil", "attach", "-readonly", "-nobrowse"]
    if owners:
        cmd += ["-owners", "on"]
    if not verify:
        cmd.append("-noverify")
    subprocess.run(cmd + ["-mountpoint", mountpoint, str(dmg)], check=True, capture_output=True)
    return mountpoint


def detach(mountpoint):
    subprocess.run(["hdiutil", "detach", str(mountpoint)], check=True, capture_output=True)
