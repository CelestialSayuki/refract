"""独立系统卷的写回核对、Cryptex 收尾与 Data 初始化。"""
import json
import plistlib
import re
import subprocess
from pathlib import Path

from core import log
from core.mountpoints import N66_DATA
from core.slots import DATA_MARKER
from patches.device.s8000.impl.rootfs.jetsam import update_jetsam
from . import cryptexes


def systembag_state(rd):
    """对已挂载的目标 Data 只做文件类型和非空检查，返回状态码。"""
    return rd.sh(
        f"cd {N66_DATA} || exit 1; f=keybags/systembag.kb; "
        "if test -L keybags || test -L \"$f\"; then echo link; "
        "elif test -e \"$f.writing\" || test -L \"$f.writing\"; then echo pending; "
        "elif ! test -e keybags; then echo nodir; "
        "elif ! test -d keybags; then echo invalid; "
        'elif ! test -e "$f"; then echo nofile; '
        "elif ! test -f \"$f\"; then echo invalid; "
        "elif ! test -s \"$f\"; then echo empty; else echo present; fi"
    ).strip()


def systembag_issue(rd, *, allow_missing=False):
    """对已挂载的目标 Data 只做文件类型和非空检查。"""
    status = systembag_state(rd)
    if allow_missing and status in (b"nodir", b"nofile"):
        return None
    return {b"invalid": "密钥包路径类型异常", b"present": None, b"link": "路径含符号链接", b"nodir": "缺少 keybags 目录",
            b"pending": "存在未完成的 systembag.kb.writing",
            b"nofile": "未找到普通文件 systembag.kb", b"empty": "systembag.kb 为空"}.get(
                status, "未知检查结果")


def require_systembag(ctx, *, allow_missing=False):
    """在已挂载的 Data 上核对密钥包，不能仅凭 System 断点或槽位标记判断。"""
    issue = systembag_issue(ctx.ssh, allow_missing=allow_missing)
    if issue:
        log.die(f"Data s{ctx.t['mounts']['data_b']}：{issue}。无法确认 keybags/systembag.kb 就绪，"
                "停止收尾，避免启动后进入 Recovery。请保留现有分卷，系统模板无法生成密钥包。")


def validate_data(ctx, *, allow_new=False, consume=True):
    """先检查标记和密钥包。只能在刚创建且核对过 UUID 的卷上复制模板。"""
    marker = N66_DATA + DATA_MARKER
    value = ctx.ssh.sh(
        f"if test -L {marker}; then echo invalid; "
        f"elif test -f {marker}; then printf 'slot='; cat {marker}; "
        f"elif test -e {marker}; then echo invalid; else echo missing; fi"
    ).rstrip(b"\n")
    fresh = getattr(ctx, "n66_new_data", None)
    if value == b"missing":
        if not allow_new or not fresh or fresh != getattr(ctx, "n66_selected_data", None):
            log.die("目标 Data 缺少系统标记，未确认是新卷，保留现有内容")
    elif value != b"slot=" + ctx.slot["id"].encode():
        log.die("目标 Data 标记异常或属于另一系统，保留现有内容")
    # 新卷可先准备 System，收尾复制模板前和验证断点时仍须有有效文件。
    require_systembag(ctx, allow_missing=value == b"missing" and not consume)
    if fresh and consume:
        # 写入前消耗新卷记录。中途断线也不能自动覆盖部分初始化的 Data。
        ctx.n66_new_data = None
        ctx.installation.save_layout()
    return value != b"missing"


def report_panic(ctx):
    """不另挂卷，只读本槽位已有的系统 panic。无报告不能证明通过了早期启动。"""
    rd = ctx.ssh
    index = ctx.t["mounts"]["data_b"]
    if index in ctx.t["slices"].values() or ctx.slot["data"] != index:
        return
    mounts = rd.sh("/sbin/mount", check=False).decode(errors="replace").splitlines()
    if not any(line.startswith(f"/dev/disk0s1s{index} on {N66_DATA} ") for line in mounts):
        return
    marker = N66_DATA + DATA_MARKER
    if rd.sh(f"test ! -L {marker} && cat {marker}", check=False).strip() != ctx.slot["id"].encode():
        return
    folder = f"{N66_DATA}/mobile/Library/Logs/CrashReporter"
    guard = " && ".join(f"test ! -L {path}" for path in (*Path(folder).parents[:-1], folder))
    names = rd.sh(f"{guard} && cd {folder} && "
                  'for f in panic-full-*.ips panic-base-*.ips; do '
                  'test -f "$f" && test ! -L "$f" && echo "$f"; done', check=False)
    reports = {}
    for name in names.decode(errors="replace").splitlines():
        match = re.fullmatch(r"panic-(full|base)-(\d{4}-\d{2}-\d{2}-\d{6})(?:\.\d+)?\.ips", name)
        if match:
            reports[match[2], match[1]] = name
    if not reports:
        log.log(f"s{index} 未找到可读的 panic 报告，无法据此判断启动阶段")
        return
    name = reports[max(reports)]
    # 只读最多 16 KiB，不输出设备标识、进程清单或完整报告。
    raw = rd.sh(f"{guard} && cd {folder} && test ! -L {name} && "
                f"dd if={name} bs=4096 count=4 2>/dev/null", check=False)
    text = raw.decode(errors="replace")
    if not re.search(r'"(?:os_version|build)"\s*:\s*"[^"]*\b' + re.escape(ctx.t["build"]) + r'\b', text):
        log.log(f"s{index} 最新 {name} 未确认属于目标系统，忽略")
        return
    # panicString 可能比读取窗口长，首行完整即可。
    match = re.search(r'"panicString"\s*:\s*"((?:[^"\\]|\\[^nr])*)(?="|\\[nr])', text)
    if match:
        try:
            line = json.loads('"' + match[1] + '"')
        except ValueError:
            line = ""
        if line:
            log.warn(f"s{index} {name} " + "".join(c for c in line[:240] if c.isprintable()))
            return
    log.warn(f"s{index} {name} 属于目标版本，未读到 panic 首行")


def finish(ctx):
    rd = ctx.ssh
    source = Path(ctx.wk("kc.lzss"))
    dest = "/mnt6/System/Library/Caches/com.apple.kernelcaches/kernelcache"
    if rd.sh(f"cat {dest}") != source.read_bytes():
        log.die("目标 System 上的内核缓存与本地 kc.lzss 不一致，请用 patch-rootfs 同步后再核对")
    info = plistlib.loads(rd.sh("cat /mnt6/System/Library/CoreServices/SystemVersion.plist"))
    if info.get("ProductBuildVersion") != ctx.t["build"]:
        log.die("写回的系统版本不匹配")
    cryptexes.finish(ctx)
    # 保留旧安装单独重跑 rootfs-finalize 时的升级路径。
    if "rootfs.jetsam" not in getattr(ctx, "patch_reports", {}):
        update_jetsam(ctx)
    ctx.installation.mount_data()
    marked = validate_data(ctx, allow_new=True)
    if marked:
        try:
            report_panic(ctx)
        except (OSError, subprocess.TimeoutExpired):
            log.warn("未能读取目标 Data 的 panic 摘要")
    if not marked:
        # Data 的密钥包不属于系统模板。即使缺少槽位标记，也保留已有目录。
        rd.copy_tree("/mnt6/private/var", N66_DATA, exclude=("./keybags",))
    rd.sh(f"test -d {N66_DATA}/mobile")
    rd.sh(f"test -d {N66_DATA}/db")
    rd.sync()
