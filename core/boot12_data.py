"""重建原机 iOS 12 的 Data（s2）：清空后建新 systembag（保留 BAG1，不影响别的系统），再从系统镜像铺 /private/var。

    python3 -m core.boot12_data --yes      设备在 ramdisk。12 里的数据全部清空，之后要重新激活

用于 BAG1 被别的系统换掉、12 开机报 fileIV to wipeIV mismatch 进恢复模式之后。原机恢复时 var 只放在 Data 里，s1 那份是空的，所以模板取自镜像。
"""
import os
import plistlib
import sys
from pathlib import Path

from patches.lib.keys.systembag import ensure_systembag

from . import dmg, log, rootread, slots_device, target
from .boot12 import system_image
from .context import Context, REPO
from .ramdisk import Ramdisk

TEMPLATE = "private/var"


def rebuild():
    native = target.native()
    native["mounts"] = {"native": 1, "system_b": 1, "data_b": 2}
    ctx = Context(native, workdir=str(Path(REPO) / "build/ios12-data"))
    source = Path(dmg.attach(Path(system_image(ctx)), ctx.wk("mount")))
    rd = Ramdisk(ctx)
    try:
        if plistlib.loads((source / "System/Library/CoreServices/SystemVersion.plist").read_bytes())["ProductBuildVersion"] != "16H88":
            log.die("系统镜像不是 12.5.8")
        rd.start_proxy()
        if not rd._alive():
            log.die("ramdisk 没连上")
        ctx._ssh = rd
        rd.umount("/mnt1", "/mnt2", "/mnt6", "/mnt7")
        rd.mount(1, "/mnt1", ro=True)
        if plistlib.loads(rd.sh("cat /mnt1/System/Library/CoreServices/SystemVersion.plist"))["ProductBuildVersion"] != "16H88":
            log.die("s1 不是 12.5.8")
        rd.umount("/mnt1")
        slots_device.wipe_slice(ctx, rd, 2)
        rd.umount("/mnt1", "/mnt6", "/mnt7")
        rd.mount(1, "/mnt6")
        ensure_systembag(ctx)
        log.log("写入 var 模板…")
        root = str(source / TEMPLATE)
        entries = sorted(os.path.relpath(os.path.join(here, name), root) for here, dirs, files in rootread.walk(root) for name in dirs + files)
        rd._tar_stream(root, entries, "/mnt7", None, None, recursive=False)     # 加密卷上不写透明压缩，全部按普通文件
        rd.sync()
        want = len(entries)
        have = int(rd.sh("find /mnt7 -mindepth 1 -not -path '/mnt7/keybags*' -not -path '/mnt7/.fseventsd*' | wc -l"))
        log.log(f"模板 {want} 项，设备上 {have} 项")
        log.log(rd.sh("ls -lan /mnt7 /mnt7/keybags /mnt7/mobile; /sbin/mount").decode(errors="replace"))
    finally:
        rd.umount("/mnt1", "/mnt6", "/mnt7")
        dmg.detach(source)


if __name__ == "__main__":
    os.environ.setdefault(target.DEVICE_ENV, "j72")
    if sys.argv[1:] != ["--yes"]:
        sys.exit(__doc__)
    rebuild()
