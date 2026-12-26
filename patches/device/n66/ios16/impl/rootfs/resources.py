"""N66AP 原机型资源和 D21 原厂启动服务。只补缺件，不替换已有文件。"""
import hashlib
import os
from pathlib import Path, PurePosixPath
import plistlib
from uuid import uuid4

from core import log
from core.dyld_cache import DyldCache
from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount

WIFI = "usr/share/firmware/wifi"
DRIVERKIT = "System/DriverKit/System/Library"
DK_CACHE = DRIVERKIT + "/dyld/dyld_shared_cache_arm64"
DK_SHA256 = "b5b158be04bb97a6f534ae5ff261778118181fa342cc046f99960b9cd853fdb0"
DEXT = "System/Library/DriverExtensions/com.apple.DriverKit-AppleBCMWLAN.dext"
FIRMWARE = DEXT + "/Firmware"
WIFI_CHIPS = ("C-4350__s-C2", "C-4350__s-C5")
MEDIA_EXPERIENCE = "System/Library/PrivateFrameworks/MediaExperience.framework"
CREATE_DIRS = {WIFI, DRIVERKIT + "/dyld", MEDIA_EXPERIENCE + "/N66"} | {
    f"{base}/{chip}" for base in (WIFI, FIRMWARE) for chip in WIFI_CHIPS
}
WLAN = (
    DEXT + "/Info.plist", DEXT + "/com.apple.DriverKit-AppleBCMWLAN",
    DRIVERKIT + "/PrivateFrameworks/BroadcomWLANDriverKit.framework/BroadcomWLANDriverKit",
)
WLAN_DIGEST = "e1fd8a0f4e14feecdb3df5029452266317e8b4023f711c933f2e458e60728010"
BLUETOOTH = ("usr/sbin/BlueTool", "usr/sbin/bluetoothd")
BLUETOOTH_DIGEST = "361044bbf63362b01af9edb107c6155b1b71945657433398e7b7b9608871b304"
WIFI_SERVICES = ("System/Library/LaunchDaemons/com.apple.wifiFirmwareLoader.plist",
                 "usr/libexec/wifiFirmwareLoader")
WIFI_SERVICE_DIGEST = "f52660bb8417b85a437f9023fd80b43d1e31874b701038e06268bbdf7ee0a209"
LINK = "usr/libexec/init_data_protection"
SERVICES = (
    "System/Library/LaunchDaemons/com.apple.mobile.keybagd.plist",
    "System/Library/xpc/launchd.plist",
    "sbin/launchd",
    "sbin/mount",
    "usr/libexec/FinishRestoreFromBackup",
    "usr/libexec/MSUEarlyBootTask",
    "usr/libexec/keybagd",
    "usr/libexec/launchd_cache_loader",
    "usr/libexec/seputil",
    "usr/libexec/usermanagerd",
)
# 19H422 / 20H392。按路径排序后，逐个拼接路径、NUL 和二进制 SHA-256。
WIFI_DIGEST = "5d7605b949e378956866c0f0be689d7e2ef49d8f8257586c65d944eb760c7a76"
NATIVE = (
    ("usr/lib/bbmasks/N66_*.dmc", 11, "87b48325c5a1f92b773a29e8d8a66810d674d98e5f5d9364c526c86a9d0fc632"),
    ("System/Library/ProductDocuments/RegulatoryImages/RegulatoryInfo-N66AP-*.png", 8,
     "13e946c0b10e4b561c2a261eab22502dad6848b3e144b50ef9288a839aff8361"),
)
SERVICE_DIGEST = "e89e9d8e6d17eaeb39fd24085e73516993d4983304fe972549dea553d25589f4"


def _group(root, paths, count, digest):
    files = {}
    check = hashlib.sha256()
    for path in sorted(paths):
        rel = path.relative_to(root)
        if (not path.is_file() or path.resolve() != root.resolve() / rel
                or not path.stat().st_size):
            log.die(f"原厂资源缺失或路径异常：{rel}")
        raw = path.read_bytes()
        check.update(str(rel).encode() + b"\0" + hashlib.sha256(raw).digest())
        files[str(rel)] = raw
    if len(files) != count or check.hexdigest() != digest:
        log.die(f"原厂资源清单或摘要与 N66AP 19H422 / D21AP 20H392 不符（预期 {count} 项）")
    return files


def bluetooth_inventory(system):
    return _group(system, (system / p for p in BLUETOOTH), len(BLUETOOTH), BLUETOOTH_DIGEST)


def wifi_inventory(native, system, cryptex_os):
    # D21 的驱动运行在 DriverKit 中。独立 System 不挂载原机 Preboot，
    # 因此需将原厂缓存放在 DriverKit 自己的 dyld 查找路径。
    cache = cryptex_os / DK_CACHE
    if cache.resolve() != cryptex_os.resolve() / DK_CACHE or not cache.is_file():
        log.die("缺少 D21 DriverKit 缓存或路径异常")
    data = cache.read_bytes()
    if hashlib.sha256(data).hexdigest() != DK_SHA256:
        log.die("D21 DriverKit 缓存与 20H392 不符")
    with DyldCache(cache) as d:
        for framework in ("CoreCaptureDriverKit", "IO80211DriverKit"):
            if f"/{DRIVERKIT}/PrivateFrameworks/{framework}.framework/{framework}" not in d.images:
                log.die(f"DriverKit 缓存缺少 {framework}")
    stock = _group(system, (system / p for p in WLAN), len(WLAN), WLAN_DIGEST)
    stock.update(_group(system, (system / p for p in WIFI_SERVICES), len(WIFI_SERVICES), WIFI_SERVICE_DIGEST))
    wifi = _group(native, native.glob(WIFI + "/*/*"), 33, WIFI_DIGEST)
    info = plistlib.loads(stock[DEXT + "/Info.plist"])
    core = info["IOKitPersonalities"]["DriverKit_AppleBCMWLANCore"]
    awdl = core["DriverKit_IO80211AWDL"]
    if (awdl.get("IO80211VirtualInterfaceRole") != "AirLink"
            or awdl.get("IOUserClass") != "AppleBCMWLANProximityInterface"):
        log.die("D21 无线驱动缺少 AWDL 匹配项")
    # 保留原厂 D21 固件目录。将已核对的 N66 固件也放在 dext 读取的相对路径。
    firmware = {FIRMWARE + name[len(WIFI):]: raw for name, raw in wifi.items() if name.startswith(WIFI + "/")}
    return {**stock, **wifi, **firmware, DK_CACHE: data}


def inventory(native, system):
    if not (system / LINK).is_symlink() or os.readlink(system / LINK) != "seputil":
        log.die("D21 init_data_protection 不是原厂 seputil 链接")
    files = _group(system, (system / p for p in SERVICES), len(SERVICES), SERVICE_DIGEST)
    for pattern, count, digest in NATIVE:
        files.update(_group(native, native.glob(pattern), count, digest))
    return files


def _parents(rd, names):
    directories = {p for name in names for p in PurePosixPath(name).parents if p.parts}
    missing = []
    for item in sorted(directories, key=lambda p: len(p.parts)):
        path = f"/mnt6/{item}"
        status = rd.sh(f"if test -L {path}; then echo link; elif test -d {path}; then echo dir; "
                       f"elif ! test -e {path}; then echo absent; else echo other; fi").strip()
        if status == b"absent" and str(item) in CREATE_DIRS:
            missing.append(path)
        elif status != b"dir":
            log.die(f"目标目录缺失、类型异常或含链接：{path}")
    return missing


def _missing(rd, name, expected):
    path = "/mnt6/" + name
    result = rd.sh(f"if test -L {path}; then echo link; elif ! test -e {path}; then echo absent; "
                   f"elif test -f {path}; then printf 'file\\n' && cat {path}; else echo other; fi")
    if result == b"absent\n":
        return True
    if result != b"file\n" + expected:
        log.die(f"已有文件与原厂内容或类型不符，保留原状：{path}")
    return False


def _link_missing(rd):
    path = "/mnt6/" + LINK
    result = rd.sh(f"if test -L {path}; then printf 'link '; /usr/bin/stat -f '%Y' {path}; "
                   f"elif test -e {path}; then echo occupied; else echo absent; fi")
    if result == b"absent\n":
        return True
    if result != b"link seputil\n":
        log.die("目标 init_data_protection 链接异常，保留原状")
    return False


def _add(rd, name, data, *, executable=False):
    # 同目录暂存，回读通过后用硬链接发布，禁止覆盖并发出现的文件。
    dest = "/mnt6/" + name
    tmp = dest + ".refract-" + uuid4().hex
    mode = "755" if executable else "644"
    if (name in SERVICES + WLAN + WIFI_SERVICES + BLUETOOTH or name == DK_CACHE) and not name.endswith(".plist"):
        mode = "555" if name == "sbin/mount" else "755"
    group = 80 if name == "System/Library/xpc/launchd.plist" else 0
    try:
        rd.sh(f"umask 077; set -C; cat > {tmp}", data=data)
        if rd.sh(f"cat {tmp}") != data:
            log.die(f"写入临时文件后回读失败：{name}")
        rd.sh(f'/usr/sbin/chown 0:{group} "{tmp}" && chmod {mode} {tmp} && '
              f'test ! -e {dest} && test ! -L {dest} && ln {tmp} {dest}')
    finally:
        rd.sh(f"rm -f {tmp}", check=False)


def reconcile(ctx, files, *, verify_only=False, system_link=True, executables=()):
    check_mount(ctx, readonly=verify_only)
    rd = ctx.ssh
    # 在任何写入前先核对全部目录、系统版本、文件和链接，避免部分覆盖。
    version = "System/Library/CoreServices/SystemVersion.plist"
    dirs = _parents(rd, [*files, version] + ([LINK] if system_link else []))
    path = "/mnt6/" + version
    info = plistlib.loads(rd.sh(f"test ! -L {path} && test -f {path} && cat {path}"))
    if info.get("ProductBuildVersion") != "20H392":
        log.die("目标 System 不是 20H392")
    link = system_link and _link_missing(rd)
    missing = [name for name, raw in files.items() if _missing(rd, name, raw)]
    if verify_only:
        return missing + ([LINK] if link else [])
    for path in dirs:
        rd.sh(f"mkdir -m 755 {path}")
    for name in missing:
        _add(rd, name, files[name], executable=name in executables)
        if _missing(rd, name, files[name]):
            log.die(f"资源写回后丢失：{name}")
    if link:
        rd.sh(f"ln -s seputil /mnt6/{LINK}")
        if _link_missing(rd):
            log.die("init_data_protection 链接回读失败")
    if missing or link:
        rd.sync()
    return missing + ([LINK] if link else [])
