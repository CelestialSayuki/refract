"""挂载 D21AP 的三个只读镜像，使用上下文已有的卸载机制。"""
import os
from pathlib import Path
import plistlib
import subprocess

from core import dmg, log
from patches.device.s8000.impl.rootfs.jetsam import JETSAM
from .cryptexes import inventory


def mount_image(ctx, key):
    if key in ctx._source_mounts:
        return Path(ctx._source_mounts[key][1])
    path = ctx.derived(key)
    point = ctx.wk(os.path.join("mounts", key))
    if dmg.attachments(path):
        log.die(f"{key} 镜像正在使用，请先卸载：{path}")
    try:
        source = dmg.attach(path, point, verify=True)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode(errors="replace").strip()
        log.die(f"无法只读挂载 {path}：{detail or exc}")
    ctx._source_mounts[key] = (point, source)
    ctx._owned_source_mounts[point] = path
    if not dmg.LINUX and not dmg.owners_on(point):
        log.die(f"{key} 未保留属主")
    return Path(source)


def prepare_images(ctx):
    images = {key: mount_image(ctx, key)
              for key in ("os", "cryptex_os", "cryptex_app")}
    system = images["os"]
    version = system / "System/Library/CoreServices/SystemVersion.plist"
    with version.open("rb") as stream:
        info = plistlib.load(stream)
    if info.get("ProductBuildVersion") != ctx.t["build"] or info.get("ProductVersion") != ctx.t["os_version"]:
        log.die("D21AP 系统镜像的版本不匹配")
    if (version.stat().st_uid, version.stat().st_gid) != (0, 0) or not (system / "sbin/launchd").stat().st_size:
        log.die("D21AP 系统镜像的属主或文件解压异常")
    for name in ("OS", "App"):
        link = system / "System/Cryptexes" / name
        if not link.is_symlink() or os.readlink(link) != f"../../private/preboot/Cryptexes/{name}":
            log.die(f"系统镜像的 Cryptex 链接异常：{name}")
    try:
        with (images["cryptex_os"] / "System/Library/CoreServices/SystemVersion.plist").open("rb") as stream:
            system_os = plistlib.load(stream)
        if system_os.get("ProductBuildVersion") != ctx.t["build"]:
            raise ValueError("SystemOS 与系统构建号不同")
        # rootfs 阶段结束后镜像会卸载，收尾使用同一次读取的系统表。
        ctx.n66_jetsam_base = (system / JETSAM.format("D21")).read_bytes()
        ctx.n66_boot_files = inventory(images)
    except (OSError, ValueError, plistlib.InvalidFileException) as exc:
        log.die(f"D21AP 系统文件或 Cryptex 校验失败：{exc}")
    ctx.install_images = images
    log.log("D21AP 系统与两个 Cryptex 镜像已就绪")
