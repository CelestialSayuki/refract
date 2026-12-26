"""Keep the D21 Cryptex content on System, outside N66's Preboot mount."""
import hashlib
from pathlib import Path
import re
from uuid import UUID

from core import log
from core.dyld_cache import DyldCache

SYSTEM = "/mnt6"
STORE = SYSTEM + "/System/Library/RefractCryptexes"
LEGACY = SYSTEM + "/private/preboot/Cryptexes"
CACHE = "System/Library/Caches/com.apple.dyld"
MAIN = "dyld_shared_cache_arm64"
APP_FILE = "usr/libexec/webbookmarksd"
# Paths are relative to each link's parent. Keep the dyld fallback on System too.
LINKS = {
    "System/Cryptexes/OS": ("../../private/preboot/Cryptexes/OS", "../Library/RefractCryptexes/OS"),
    "System/Cryptexes/App": ("../../private/preboot/Cryptexes/App", "../Library/RefractCryptexes/App"),
    CACHE: ("../../../private/preboot/Cryptexes/OS/" + CACHE, "../RefractCryptexes/OS/" + CACHE),
}


def inventory(images):
    """Use the shipped cache's own UUID table, including split data/linkedit files."""
    with DyldCache(images["cryptex_os"] / CACHE / MAIN) as cache:
        for lib in ("/usr/lib/libSystem.B.dylib", "/usr/lib/system/libdyld.dylib",
                    "/System/Library/PrivateFrameworks/MobileKeyBag.framework/MobileKeyBag"):
            if lib not in cache.images:
                raise ValueError(f"dyld 缓存缺少 {lib}")
        files = {}
        for row in cache.inventory()["files"]:
            name = Path(row["path"]).name
            if not re.fullmatch(MAIN + r"(?:\.[a-zA-Z0-9]+)*", name):
                raise ValueError(f"未知的 dyld 缓存文件名 {name!r}")
            files[name] = (row["size"], UUID(row["uuid"]).bytes)
    binaries = {}
    for key, name in (("os", "sbin/launchd"), ("os", "usr/lib/dyld"), ("cryptex_app", APP_FILE)):
        path = images[key] / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"系统镜像缺少 {name}")
        binaries[name] = hashlib.sha256(path.read_bytes()).digest()
    return files, binaries


def check_mount(ctx, *, readonly=False):
    """Only the secondary System volume may be visible below /mnt6 during writes."""
    index = ctx.t["mounts"]["system_b"]
    data = ctx.t["mounts"]["data_b"]
    reserved = ctx.t["slices"].values()
    if (index == data or any(type(n) is not int or not 1 <= n <= 100 or n in reserved
                             for n in (index, data))):
        log.die("拒绝在原机卷或 Data 上部署 Cryptex")
    lines = ctx.ssh.sh("/sbin/mount").decode().splitlines()
    mounted = [line for line in lines if " on /mnt6 " in line]
    if (len(mounted) != 1 or not mounted[0].startswith(f"/dev/disk0s1s{index} ")
            or ("read-only" in mounted[0]) != readonly or any(" on /mnt6/" in line for line in lines)):
        log.die("需要单独挂载目标 System 到 /mnt6，不能有嵌套挂载")


def _directories(rd, *paths):
    rd.sh(" && ".join(f"test -d {p} && test ! -L {p}" for p in paths))


def _secure_store(rd):
    # N66 ramdisk 的 umask 为 0000。tar 只恢复 OS/App 本身的权限。
    # 仅收紧 Refract 创建的上层目录，保留已有的读、执行限制。
    guard = f"test -d {STORE} && test ! -L {STORE}"
    stat = f"/usr/bin/stat -f '%Lp' {STORE}"
    mode = rd.sh(f"{guard} && {stat}").strip()
    if not re.fullmatch(rb"[0-7]{1,4}", mode):
        log.die("无法读取 RefractCryptexes 目录权限")
    before = int(mode, 8)
    if not before & 0o022:
        return
    after = rd.sh(f"{guard} && chmod go-w {STORE} && {stat}").strip()
    if not re.fullmatch(rb"[0-7]{1,4}", after) or int(after, 8) != before & ~0o022:
        log.die("RefractCryptexes 目录权限回读不符")
    log.log(f"已收紧 RefractCryptexes 目录权限 {before:04o} → {int(after, 8):04o}")


def _validate_files(ctx, store):
    rd = ctx.ssh
    files, binaries = ctx.n66_boot_files
    _directories(rd, store, store + "/OS", store + "/App", store + "/App/System",
                 store + "/App/System/Library", store + "/App/usr", store + "/App/usr/libexec",
                 store + "/OS/System", store + "/OS/System/Library", store + "/OS/System/Library/Caches",
                 store + "/OS/" + CACHE)
    for name, expected in binaries.items():
        path = (store + "/App/" if name == APP_FILE else SYSTEM + "/") + name
        actual = rd.sh(f"test -f {path} && test ! -L {path} && test -x {path} && cat {path}")
        if hashlib.sha256(actual).digest() != expected:
            log.die(f"{path} 与安装镜像不一致")
    # One SSH round trip for all headers. The UUID is at 0x58 in dyld_v1.
    names = " ".join(files)
    command = (f"cd {store}/OS/{CACHE} || exit 1; for f in {names}; do "
               'test -f "$f" && test ! -L "$f" && /usr/bin/stat -f "%z" "$f" && '
               'dd if="$f" bs=104 count=1 2>/dev/null || { echo "$f" >&2; exit 1; }; done')
    data = rd.sh(command)
    for name, (size, uuid) in files.items():
        length, _, data = data.partition(b"\n")
        header, data = data[:104], data[104:]
        if (length != str(size).encode() or header[:16] != b"dyld_v1   arm64\0"
                or header[88:104] != uuid):
            log.die(f"{name} 大小、架构或 UUID 与本次镜像不一致")
    if data:
        log.die("dyld 缓存头回读有多余数据")
    log.log(f"已核对 launchd、dyld、AppOS 样本与 {len(files)} 个 dyld 缓存文件的大小和 UUID")


def _link_targets(rd):
    result = {}
    for rel, (old, new) in LINKS.items():
        path = SYSTEM + "/" + rel
        # A dangling link whose literal target is 'absent' is still an unknown link.
        raw = rd.sh(f"if test -L {path}; then printf 'link '; /usr/bin/stat -f '%Y' {path}; "
                    f"elif test -e {path}; then echo occupied; else echo absent; fi")
        if raw == b"absent\n":
            result[rel] = None
        elif raw in (f"link {old}\n".encode(), f"link {new}\n".encode()):
            result[rel] = raw[5:-1].decode()
        else:
            log.die(f"拒绝替换未知文件或链接 {path} → {raw!r}")
    return result


def deploy(ctx):
    """Called after streaming the base OS. Never follow the stock Preboot links."""
    rd = ctx.ssh
    check_mount(ctx)
    _directories(rd, SYSTEM + "/System", SYSTEM + "/System/Library")
    rd.sh(f"test ! -L {STORE} && (test -d {STORE} || mkdir -m 755 {STORE}) && "
          f"test ! -L {STORE}/OS && test ! -L {STORE}/App")
    for name in ("OS", "App"):
        rd.deploy_path(str(ctx.install_images["cryptex_" + name.lower()]), f"{STORE}/{name}")
    finish(ctx, migrate=False)
    rd.sync()


def finish(ctx, *, migrate=True):
    """Repair an older inline installation without copying or rewriting the Data volume."""
    rd = ctx.ssh
    check_mount(ctx)
    _directories(rd, SYSTEM + "/sbin", SYSTEM + "/usr", SYSTEM + "/usr/lib",
                 SYSTEM + "/System", SYSTEM + "/System/Library",
                 SYSTEM + "/System/Library/Caches", SYSTEM + "/System/Cryptexes")
    current = _link_targets(rd)
    existing = rd.sh(f"test -e {STORE} || test -L {STORE} || echo absent").strip() != b"absent"
    if not existing:
        if not migrate:
            log.die("System 缺少新部署的 Cryptex 目录")
        _directories(rd, SYSTEM + "/private", SYSTEM + "/private/preboot")
        if rd.sh(f"test -d {LEGACY} && echo yes || true").strip() != b"yes":
            log.die("System 内没有可迁移的 Cryptex，需从本地 D21 镜像重新部署，不能借用原机 Preboot")
        _validate_files(ctx, LEGACY)
        # Refuse extra content or a cross-volume copy. A retry after mv sees STORE.
        rd.sh(f'from_dev=$(/usr/bin/stat -f %d {LEGACY}) && to_dev=$(/usr/bin/stat -f %d {SYSTEM}) && '
              'test -n "$from_dev" && test "$from_dev" = "$to_dev" && '
              f'test "$(LC_ALL=C ls -1A {LEGACY})" = "$(printf \'App\\nOS\')" && '
              f'test ! -e {STORE} && test ! -L {STORE} && mv {LEGACY} {STORE}')
        log.log("已在目标 System 卷内迁移旧版 Cryptex，未写入 Preboot")
    _validate_files(ctx, STORE)
    _secure_store(rd)
    for rel, (_, target) in LINKS.items():
        if current[rel] != target:
            rd.sh(f"ln -sfn {target} {SYSTEM}/{rel}")
    if _link_targets(rd) != {rel: pair[1] for rel, pair in LINKS.items()}:
        log.die("Cryptex 链接回读不一致")
    rd.sh(f"test -s {SYSTEM}/{CACHE}/{MAIN} && "
          f"test -s {SYSTEM}/System/Cryptexes/OS/{CACHE}/{MAIN} && "
          f"test -s {SYSTEM}/System/Cryptexes/App/{APP_FILE}")
