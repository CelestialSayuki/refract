"""SSH ramdisk 内的挂载点。N66 的 /mnt7 由 Apple 的 xART 服务长期占用。"""
from . import log

N66_DATA = "/mnt3"
N66_XART = "/mnt7"


def data_mountpoint(target):
    return N66_DATA if target.get("device", {}).get("id") == "n66" else "/mnt7"


def check_volume(mounts, index, point, *, allow_free=False, readonly=False, protected=False):
    """验证卷号与挂载点一一对应。拒绝占用、重复挂载、嵌套挂载和挂载参数不匹配。"""
    if not mounts:
        log.die(f"挂载表为空，无法确认 {point} 的卷身份")
    device = f"/dev/disk0s1s{index}"
    found = False
    for line in mounts:
        source, sep, rest = line.partition(" on ")
        where, start, options = rest.partition(" (")
        if not source or not sep or not where.startswith("/") or not start or not options.endswith(")"):
            log.die(f"挂载表格式异常，无法确认 {point} 的卷身份")
        if source != device and where != point and not where.startswith(point + "/"):
            continue
        if source != device or where != point or found:
            log.die(f"{point} 需要 {device}，当前挂载冲突：{source} on {where}。保留现有挂载。")
        flags = [flag.strip() for flag in options[:-1].split(",")]
        if flags[0] != "apfs" or readonly != bool({"ro", "read-only"}.intersection(flags)):
            access = "只读" if readonly else "可写"
            log.die(f"{point} 未确认为{access} APFS 卷，保留现有挂载")
        if protected and "protect" not in flags:
            log.die(f"{point} 没有报告 protect，停止访问 Data")
        found = True
    if not found and not allow_free:
        log.die(f"未确认 {device} 已挂载到 {point}")
    return found
