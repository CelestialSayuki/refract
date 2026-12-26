"""N66 机型内存参数和目标系统的 launchd 服务表。"""
import plistlib
from pathlib import Path
from uuid import uuid4

from core import log

JETSAM = "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist"
WEB_CONTENT_LIMITS = (
    ("XPCService", "Override", "com.apple.WebKit.WebContent", "ActiveSoftMemoryLimit"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent", "InactiveSoftMemoryLimit"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent.Development", "ActiveSoftMemoryLimit"),
    ("XPCService", "Override", "com.apple.WebKit.WebContent.Development", "InactiveHardMemoryLimit"),
)
LEGACY_VALUES = (
    ("PListDevice",),
    ("System", "Override", "Global", "KernelHighWaterMark"),
    ("System", "Override", "Global", "DarkBootSystemUIHardLimit"),
    ("System", "Override", "Global", "UserReclaimableLimit"),
)


def compose_jetsam(native, base, *, legacy=False):
    """沿用 16 的服务及优先级。只从 N66 取机型信息与内存参数。"""
    src = plistlib.loads(native)
    if src["Version4"]["PListDevice"]["MemoryCapacity"] != "2048":
        raise ValueError("N66 内存配置不符")
    # 19H422 没有 N56 的三个 SystemApp 覆盖项。保留目标系统的服务和优先级。
    paths = LEGACY_VALUES if legacy else LEGACY_VALUES + WEB_CONTENT_LIMITS
    result = plistlib.loads(base)
    for path in paths:
        source, dest = src["Version4"], result["Version4"]
        for key in path[:-1]:
            source, dest = source[key], dest.setdefault(key, {})
        dest[path[-1]] = source[path[-1]]
    return plistlib.dumps(result, fmt=plistlib.FMT_BINARY)


def update_jetsam(ctx):
    rd = ctx.ssh
    rel = JETSAM.format("N66")
    dest = f"/mnt6/{rel}"
    # prepare 已校验原机系统并只读挂载，快照模式则完全从快照读取。
    if ctx.donor_dir:
        native = (Path(ctx.donor_dir) / rel).read_bytes()
    else:
        native = rd.sh(f"cat /mnt1/{rel}")
    try:
        payload = compose_jetsam(native, ctx.n66_jetsam_base)
    except (KeyError, TypeError, ValueError, plistlib.InvalidFileException) as exc:
        log.die(f"N66 Jetsam 表无法合成：{exc}")
    directory = "/mnt6/System/Library/LaunchDaemons"
    current = rd.sh(f"test -d {directory} && test ! -L {directory} && "
                    f"test -f {dest} && test ! -L {dest} && cat {dest}")
    if current == payload:
        log.log("N66 已使用 iOS 16 Jetsam 表")
        return
    if current != native and current != compose_jetsam(native, ctx.n66_jetsam_base, legacy=True):
        log.die("目标 N66 Jetsam 表已有其他修改，保留现有内容")
    # 同目录临时文件经过回读再原子替换，传输中断不截断现有启动配置。
    tmp = f"{directory}/.refract-jetsam-{uuid4().hex}"
    try:
        staged = rd.sh(f"umask 022; set -C; cat > {tmp} && chmod 644 {tmp} && cat {tmp}", data=payload)
        if staged != payload:
            log.die("N66 Jetsam 临时文件回读不符")
        rd.sh(f"mv -f {tmp} {dest}")
    finally:
        rd.sh(f"rm -f {tmp}", check=False)
    if rd.sh(f"cat {dest}") != payload:
        log.die("N66 Jetsam 表写回不符")
    log.log("已更新 N66 的 iOS 16 Jetsam 表，保留 2 GB 机型内存参数")
