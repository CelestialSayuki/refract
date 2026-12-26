"""N66 Mav13 固件与原厂运营商配置。只写独立 System，不写原机 Preboot 或基带数据卷。"""
import hashlib
from io import BytesIO
from pathlib import Path, PurePosixPath
import plistlib
from shlex import quote
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from core import log
from core.preboot import preboot_roots
from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount
from patches.device.t7000.impl.rootfs.baseband_firmware import FILES, PERSONALIZED, CARRIER_BUNDLES
from . import resources

FW = "standalone/firmware/Baseband/Mav13"
PATHS = ("usr/local/" + FW, "usr/" + FW)
FACTORY = "System/Library/Caches/com.apple.factorydata"
ARCHIVE = "usr/standalone/update/Mav13.Release.bbfw"
DIGEST = "685900a77e62845e13e74386fe3c6d519b670685c112410376dfac6784a007bb"
CARRIERS = "34720b2e5febfd8a01a02d3d8f11bee86629fe3800265b42b2deffb94174ff9c"


def inventory(native, system):
    archive = native / ARCHIVE
    if archive.resolve() != native.resolve() / ARCHIVE:
        raise ValueError("原机 Mav13 固件路径异常")
    raw = archive.read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Mav13 固件与 19H422 的 12.00.00 不符")
    with ZipFile(BytesIO(raw)) as z:
        if sorted(z.namelist()) != sorted(FILES):
            raise ValueError("Mav13 固件文件清单不符")
        files = {name: z.read(name) for name in FILES if name not in PERSONALIZED}
    root, target = native / CARRIER_BUNDLES, system / CARRIER_BUNDLES
    paths = (p for p in root.rglob("overrides_N66*") if (target / p.parent.relative_to(root)).is_dir()
             and (target / p.parent.relative_to(root)).resolve() == target.resolve() / p.parent.relative_to(root))
    carriers = resources._group(root, paths, 1112, CARRIERS)
    return files, carriers


def _pair(rd, roots):
    """票据与引导文件必须成对来自同一原机目录，不使用 IPSW 的通用 sbl1。"""
    found = []
    for root in roots:
        for suffix in PATHS:
            folder = f"{root}/{suffix}"
            paths = [quote(f"{folder}/{name}") for name in PERSONALIZED]
            check = " && ".join(f"test ! -L {p} && test -f {p} && test -s {p}" for p in paths)
            if rd.sh(f"if test ! -L {quote(folder)} && {check}; then echo pair; fi").strip() == b"pair":
                pair = {name: rd.sh(f"cat {p}") for name, p in zip(PERSONALIZED, paths)}
                if not all(pair.values()):
                    raise ValueError("原机 Mav13 个性化文件为空")
                if pair not in found:
                    found.append(pair)
    if len(found) > 1:
        raise ValueError("发现不同的原机 Mav13 票据组合，无法唯一选择")
    return found[0] if found else None


def native_files(ctx):
    rd = ctx.ssh
    if ctx.t["mounts"]["native"] != 1 or ctx.t["device"]["model"] != "n66ap":
        raise ValueError("只支持 N66AP 的原机 s1")
    ctx.installation.mount(1, "/mnt1", ro=True)
    mounts = rd.sh("/sbin/mount").decode().splitlines()
    if (not any(s.startswith("/dev/disk0s1s1 on /mnt1 ") and "read-only" in s for s in mounts)
            or any(" on /mnt1/" in s for s in mounts)):
        raise ValueError("原机 System 未独立只读挂载")
    version = plistlib.loads(rd.sh("cat /mnt1/System/Library/CoreServices/SystemVersion.plist"))
    if version.get("ProductBuildVersion") != "19H422":
        raise ValueError("原机 System 版本与 Mav13 固件不符")
    pair = _pair(rd, ["/mnt1"])
    if not pair:
        with preboot_roots(rd, ctx.t["slices"]["preboot"]) as roots:
            pair = _pair(rd, roots)
    if not pair:
        raise ValueError("原机 System 和 Preboot 未找到同目录 Mav13 的 bbticket.der 与 sbl1.mbn")
    return pair


def _directories(rd, names, create=False):
    commands = ["set -e", "umask 022"]
    for name in sorted(names, key=lambda s: (s.count("/"), s)):
        path = quote("/mnt6/" + name)
        commands.append(f"test ! -L {path}")
        if create:
            commands.append(f"if test ! -e {path}; then mkdir {path}; fi")
        commands.append(f"test -d {path}")
    rd.sh("/bin/sh -e", data=("\n".join(commands) + "\n").encode())


def deploy_carriers(rd, carriers):
    # 先在唯一的空目录中解包；仅为不存在的目标建硬链接，不覆盖已有的运营商设置。
    stage = "/mnt6/.n66-carriers-" + uuid4().hex
    root = "/mnt6/" + CARRIER_BUNDLES
    names = {str(p) for item in carriers for p in PurePosixPath(CARRIER_BUNDLES, item).parents if p.parts}
    _directories(rd, names)
    rd.sh(f"mkdir -m 700 {stage}")
    try:
        with TemporaryDirectory() as tmp:
            for name, data in carriers.items():
                path = Path(tmp, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(0o644)
            rd.deploy_path(tmp, stage, uid=0, gid=0)
        checks, adds = [], []
        for name, data in carriers.items():
            src, dst = quote(f"{stage}/{name}"), quote(f"{root}/{name}")
            checks.append(f'test -f {src} && test ! -L {src} && test "$(/usr/bin/stat -f %z {src})" = {len(data)} || exit 1')
            checks.append(f"test ! -L {dst}; if test -e {dst}; then test -f {dst}; fi")
            adds.append(f"if test ! -e {dst}; then ln {src} {dst}; fi")
        rd.sh("/bin/sh -e", data=("\n".join(checks + adds) + "\n").encode(), timeout=300)
    finally:
        rd.sh(f"rm -rf {stage}", check=False)


def deploy(ctx, files, carriers):
    check_mount(ctx)
    rd = ctx.ssh
    pair = native_files(ctx)
    check_mount(ctx)
    if set(files).intersection(PERSONALIZED) or set(pair) != set(PERSONALIZED):
        raise ValueError("Mav13 来源混合")
    directories = {str(p) for name in PATHS for p in PurePosixPath(name, "x").parents if p.parts}
    _directories(rd, directories, create=True)
    firmware = {f"{base}/{name}": data for base in PATHS for name, data in {**files, **pair}.items()}
    missing = [name for name, raw in firmware.items() if resources._missing(rd, name, raw)]
    for name in missing:
        resources._add(rd, name, firmware[name])
    # 原机快照没有 factorydata，直接取只读 s1。保留目标中已有的数据。
    _directories(rd, {"System", "System/Library", "System/Library/Caches", FACTORY})
    rd.sh(f"if test -d /mnt1/{FACTORY} && test ! -L /mnt1/{FACTORY}; then "
          f"cp -Rn /mnt1/{FACTORY}/. /mnt6/{FACTORY}/; fi")
    deploy_carriers(rd, carriers)
    rd.sh("sync")
    log.log(f"Mav13 核对 {len(firmware)} 项，补写 {len(missing)} 项，运营商配置 {len(carriers)} 项")
