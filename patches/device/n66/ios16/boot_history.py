"""只读检查 N66 的 APFS 修改记录或原机收集的目标内核 panic。"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory

from core import log
from core.mountpoints import N66_DATA, check_volume
from core.apfs import Apfs, BS, NAME_OFF, ROLE_OFF


# Apple File System Reference, apfs_superblock_t / apfs_modified_by_t.
# 创建记录在历史数组之前，不计入启动后的修改。
ENTRY = struct.Struct("<32sQQ")
HISTORY_START = NAME_OFF - 8 * ENTRY.size
ROOT_XID = ROLE_OFF + 4
LAST_MOD_TIME = 0x100
UNMOUNT_TIME = 0x40
INCOMPATIBLE_FEATURES = 0x38
SEALED_VOLUME = 0x20
NUM_SNAPSHOTS = 0xD8


def _utc(ns):
    return datetime.fromtimestamp(ns // 1_000_000_000, timezone.utc).isoformat() if ns else "未知"


def history(block):
    for ident, ns, xid in ENTRY.iter_unpack(block[HISTORY_START:NAME_OFF]):
        # 不输出任意卷元数据。只接受内核 APFS 驱动的版本，忽略 newfs 和 fsck。
        name = ident.split(b"\0", 1)[0]
        match = re.fullmatch(rb"apfs_kext \(([0-9]+(?:\.[0-9]+)+)\)", name)
        if match and ns and xid:
            yield match[1].decode("ascii"), _utc(ns), xid


def validate_data_mode(ctx, apfs, block):
    mode = ctx.t.get("data_protection")
    if mode is not None and (mode not in ("none", "encrypted")
                             or (apfs.enc_state(block) == "encrypted") != (mode == "encrypted")):
        log.die("目标 Data 的 APFS 加密状态与配置不符，保留现有卷")


def validate_target(apfs, slot, kind, block):
    index = slot[kind]
    if (len(block) != BS or block[32:36] != b"APSB" or not apfs.checksum_ok(block)
            or struct.unpack_from("<I", block, 36)[0] != index - 1
            or struct.unpack_from("<H", block, ROLE_OFF)[0] != 0
            or block[NAME_OFF:NAME_OFF + 256].split(b"\0", 1)[0] != slot["names"][kind].encode()):
        log.die(f"s{index} 缺失、超级块校验失败或卷身份不匹配")


def checked_pair(ctx, apfs):
    slot = ctx.slot
    indices = (slot["system"], slot["data"])
    if (indices[0] == indices[1] or any(type(i) is not int or not 1 <= i <= 100
                                       or i in ctx.t["slices"].values() for i in indices)):
        log.die("需要两条不同的 N66 目标卷记录，不能包含原机卷")
    volumes = {i: block for i, _, block in apfs.volumes() if i in indices}
    for kind, index in zip(("system", "data"), indices):
        validate_target(apfs, slot, kind, volumes.get(index, b""))
    validate_data_mode(ctx, apfs, volumes[slot["data"]])
    return volumes


def inspect_pair(ctx, apfs):
    volumes = checked_pair(ctx, apfs)
    indices = (ctx.slot["system"], ctx.slot["data"])
    for kind, index in zip(("System", "Data"), indices):
        block = volumes[index]
        role = struct.unpack_from("<H", block, ROLE_OFF)[0]
        root = struct.unpack_from("<Q", block, ROOT_XID)[0]
        modified = struct.unpack_from("<Q", block, LAST_MOD_TIME)[0]
        unmounted = struct.unpack_from("<Q", block, UNMOUNT_TIME)[0]
        log.log(f"{kind} s{index} role={role:#x} root_to_xid={root} APFS={apfs.enc_state(block)}")
        count = struct.unpack_from("<Q", block, NUM_SNAPSHOTS)[0]
        if kind == "System":
            features = struct.unpack_from("<Q", block, INCOMPATIBLE_FEATURES)[0]
            # 只描述当前卷，封印标志本身不能证明启动时认证通过。
            log.log(f"  APFS 封印标志={int(bool(features & SEALED_VOLUME))} 快照数={count}")
        else:
            log.log(f"  APFS 快照数={count}")
        log.log(f"  最后修改 {_utc(modified)}  卸载 {_utc(unmounted)}")
        rows = list(history(block))
        for version, when, xid in rows:
            log.log(f"  APFS {version}  {when}  xid={xid}")
        if not rows:
            log.log("  没有可识别的 APFS 内核修改记录")
    log.log("请对照启动时间核对 Data 最后修改时间和 2142.140.9 系列记录。"
            "历史时间可能与卸载一致，缺少记录不能排除挂载。")


@contextmanager
def _readonly_data(rd, index, *, protected=False):
    device = f"/dev/disk0s1s{index}"
    mounts = rd.sh("/sbin/mount").decode().splitlines()
    native = index == 2
    if check_volume(mounts, index, N66_DATA, allow_free=True, readonly=True, protected=protected):
        if not native:
            log.die(f"目标 Data 或 {N66_DATA} 已挂载，保留现状并停止检查")
        log.log("复用已确认的原机 s2 只读挂载，检查后保持挂载")
        yield
        return
    if protected and not native:
        rd.mount_install_volume(index, N66_DATA, ro=True, protected=True)
    else:
        options = "ro,protect" if protected else "ro"
        rd.sh(f"/sbin/mount_apfs -o {options} {device} {N66_DATA}")
    mounts = rd.sh("/sbin/mount").decode().splitlines()
    targets = [line for line in mounts if line.startswith(device + " ") or f" on {N66_DATA} " in line
               or f" on {N66_DATA}/" in line]
    if len(targets) != 1 or not targets[0].startswith(f"{device} on {N66_DATA} (apfs,"):
        log.die("无法确认目标 Data 挂载，保留现有挂载")
    try:
        check_volume(mounts, index, N66_DATA, readonly=True, protected=protected)
        yield
    finally:
        rd.sh(f"/sbin/umount {N66_DATA}")


def check_data(rd, index, system_id, *, protected=False, report=False):
    """只在 checked_pair 核对卷身份后调用。仅检查文件元数据，不读取密钥。"""
    from core.slots import DATA_MARKER
    from patches.device.s8000.ios16.impl.rootfs.independent import systembag_issue

    if protected and "ping failed" in rd._sep_ping("Data 只读检查").lower():
        log.die("SEP 未就绪，不挂载加密 Data，不在只读检查中初始化 SEP")
    with _readonly_data(rd, index, protected=protected):
        marker = N66_DATA + DATA_MARKER
        if rd.sh(f"test ! -L {marker} && test -f {marker} && cat {marker}",
                 check=False).strip() != system_id.encode():
            log.die("Data 系统标记不匹配，停止检查")
        issue = systembag_issue(rd)
        if issue:
            log.die(f"Data s{index}：{issue}，keybagd 可能重启到 Recovery。已停止检查，请保留现有分卷。")
        log.log(f"Data s{index} 的 systembag.kb 是非空普通文件，尚未验证能否加载")
        if report:
            times = rd.sh(f"cd {N66_DATA} && /usr/bin/stat -f '%B %m' keybags/systembag.kb",
                          check=False).strip()
            if re.fullmatch(rb"[0-9]{1,10} [0-9]{1,10}", times):
                birth, modified = (_utc(int(t) * 10**9) for t in times.split())
                log.log(f"  systembag.kb 创建 {birth}  修改 {modified}")
            _report_native_panics(rd)


def _report_native_panics(rd, label="目标 Data"):
    """只在已确认的只读挂载中查找原机 panic。"""
    folder = Path(N66_DATA, "mobile/Library/Logs/CrashReporter")
    guard = " && ".join(f"test ! -L {p}" for p in (*folder.parents[:-1], folder))
    prefix = f"{guard} && cd {folder} && "
    names = rd.sh(prefix + 'for f in panic-full-*.ips panic-base-*.ips; do '
                  'test -f "$f" && test ! -L "$f" && echo "$f"; done', check=False)
    reports = []
    for name in names.decode(errors="replace").splitlines():
        match = re.fullmatch(r"panic-(?:full|base)-(\d{4}-\d{2}-\d{2}-\d{6})(?:\.\d+)?\.ips", name)
        if match:
            reports.append((match[1], name))
    for _, name in sorted(reports, reverse=True)[:5]:
        raw = rd.sh(prefix + f"test ! -L {name} && test -f {name} && "
                    f"dd if={name} bs=4096 count=512 2>/dev/null", check=False)
        line = panic_line(raw.decode(errors="replace"), "disk0s1s1")
        if line and line[0] == "disk0s1s1":
            log.warn(f"{name}  原机 iOS 15  {line[1]}")
            return
    log.log(f"  {label} 检出 {len(reports)} 个可见 panic 文件，最近至多 5 份未确认有原机报告")


def native_layout(apfs, volumes, *, report=False):
    """核对 N66 原机卷及角色唯一性，不挂载卷。"""
    from core.apfs import ROLES

    expected = {1: 0x1, 2: 0x40, 3: 0x100, 6: 0x10}
    seen = set()
    for index, _, block in volumes:
        if (len(block) != BS or block[32:36] != b"APSB" or not apfs.checksum_ok(block)
                or struct.unpack_from("<I", block, 36)[0] != index - 1 or index in seen):
            log.die(f"s{index} 卷身份或超级块校验失败，停止检查")
        seen.add(index)
        role = struct.unpack_from("<H", block, ROLE_OFF)[0]
        if (index in expected or role in expected.values()) and role != expected.get(index):
            log.die(f"s{index} role={role:#x} 与 N66 原机布局冲突，停止检查")
        if report and index in expected:
            log.log(f"原机 s{index} {ROLES[role]}，最后修改 {_utc(struct.unpack_from('<Q', block, LAST_MOD_TIME)[0])}")
            for version, when, xid in history(block):
                log.log(f"  APFS {version}  {when}  xid={xid}")
        if report and index == 1:
            log.log(f"原机 System 快照数={struct.unpack_from('<Q', block, NUM_SNAPSHOTS)[0]}")
    if expected.keys() - seen:
        log.die("未找到全部原机 System、Data、xART 和 Preboot 卷")


def check_native(rd, apfs, *, metadata_only=False):
    """只读检查 N66 原机卷。不加载 SEP，不尝试解锁或创建密钥包。"""
    from core.slots import DATA_MARKER
    from patches.device.s8000.ios16.impl.rootfs.independent import systembag_issue

    volumes = list(apfs.volumes())
    native_layout(apfs, volumes, report=True)
    mode = apfs.enc_state(next(sb for i, _, sb in volumes if i == 2))
    log.log(f"原机 s2 APFS={mode}")
    if metadata_only:
        mounts = rd.sh("/sbin/mount").decode().splitlines()
        if any(f" on {N66_DATA} " in line or line.startswith("/dev/disk0s1s2 ") for line in mounts):
            log.warn("s2 或目标 Data 挂载点已占用，保留现状")
        elif mounts:
            log.log(f"s2 未挂载，{N66_DATA} 空闲")
        return
    if mode == "encrypted" and "ping failed" in rd._sep_ping("原机只读检查").lower():
        log.warn("当前 ramdisk 的 SEP 未就绪，跳过 s2 文件检查。无法据此判断原机密钥包状态。")
        return
    with _readonly_data(rd, 2, protected=mode == "encrypted"):
        marker = N66_DATA + DATA_MARKER
        rd.sh(f"test ! -L {marker} && test ! -e {marker}")
        issue = systembag_issue(rd)
        if issue:
            log.warn(f"原机 s2 只读检查：{issue}。未解锁时可能不可见，不据此重建。")
        else:
            log.log("原机 s2 的 systembag.kb 是非空普通文件，未验证能否加载")
        _native_log_times(rd)
        _report_native_panics(rd, label="原机 s2")


def _native_log_times(rd):
    """只按固定路径读取时间戳，避免把上一次成功开机的旧记录当成故障证据。"""
    for name in ("keybags/systembag.kb", "logs/AKSSetup.log", "logs/keybagd.log.0",
                 "log/com.apple.xpc.launchd/launchd.log"):
        guard = " && ".join(f"test ! -L {d}" for d in Path(name).parents if d != Path("."))
        stamp = rd.sh(f"cd {N66_DATA} && {guard} && test ! -L {name} && test -f {name} "
                      f"&& /usr/bin/stat -f '%m' {name}", check=False).strip()
        if re.fullmatch(rb"[0-9]{1,10}", stamp):
            log.log(f"  {name} 最后修改 {_utc(int(stamp) * 10**9)}")
        else:
            log.warn(f"  {name} 修改时间不可见")


def panic_line(raw, root):
    return _classify_panic(raw, root)[0]


def _classify_panic(raw, root):
    """返回匹配的首行和筛选原因。未匹配的报告只显示分类，不输出正文。"""
    # .ips 通常是单行元数据加一个 JSON 对象。原机收集时元数据可能写着 15.8.8。
    try:
        decoder = json.JSONDecoder()
        raw = raw.lstrip("\ufeff \r\n\t")
        report, end = decoder.raw_decode(raw)
        if raw[end:].strip():
            report = json.loads(raw[end:])
    except ValueError:
        return None, "JSON 不完整或格式不符"
    if not isinstance(report, dict):
        return None, "报告正文不是 JSON 对象"
    text = report.get("panicString")
    if not isinstance(text, str) or not text.strip():
        return None, "缺少 panicString"
    # 原机收集的跨版本报告可能同时包含两个内核。优先看 panic 正文，
    # 仅当正文没有版本时使用报告的 kernel 字段，不能合并后判作冲突。
    major = 21 if root in ("md0", "disk0s1s1") else 22
    version_pattern = r"Darwin Kernel Version (\d+)\."
    versions = set(re.findall(version_pattern, text))
    if not versions:
        versions = set(re.findall(version_pattern, str(report.get("kernel", ""))))
    if not versions:
        return None, "缺少 Darwin 内核版本"
    if len(versions) > 1:
        return None, "同一字段含多个 Darwin 版本，无法判断"
    if versions != {str(major)}:
        return None, "Darwin " + "/".join(sorted(versions)) + "，内核版本不匹配"
    roots = re.findall(r"\brd=([^\s\x00]+)", text)
    if roots and set(roots) != {root}:
        return None, f"Darwin {major}，根卷不匹配或存在冲突"
    first = "".join(c for c in text.strip().splitlines()[0][:240] if c.isprintable())
    return (root if roots else "未记录根卷，需核对时间", first), None


def native_panic(folder, ecid, root, *, kc_mtime=None):
    """只复制 panic 报告到临时目录，锁定同一台已配对的设备。"""
    def query(*args):
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=60).decode().strip()

    try:
        udid = query("ideviceinfo", "-k", "UniqueDeviceID")
        if not udid or int(query("ideviceinfo", "-u", udid, "-k", "UniqueChipID"), 0) != int(ecid, 16):
            log.die("原机与 N66 系统记录不匹配")
        query("idevicecrashreport", "-u", udid, "--keep", "--filter", "panic-", folder)
    except (OSError, ValueError, subprocess.SubprocessError):
        log.die("无法读取原机报告，请确认已配对并安装 ideviceinfo 和 idevicecrashreport")
    files = []
    received = 0
    for path in Path(folder).rglob("panic-*"):
        if path.is_symlink() or not path.is_file():
            continue
        received += 1
        match = re.fullmatch(r"panic-(full|base)-(\d{4}-\d{2}-\d{2}-\d{6})(?:\.\d+)?\.ips(?:\.synced)?", path.name)
        if match:
            files.append((match[2], match[1], path))
    if root == "md0":
        log.log(f"收到 {received} 个 panic-* 文件，其中 {len(files)} 个符合 full/base 报告文件名格式。")
        if not received:
            log.log("本次没有复制到 panic 文件，无法判断是否发生过 panic。")
            return
    uncertain = 0
    for index, (_, _, path) in enumerate(sorted(files, reverse=True)):
        raw = path.read_text(encoding="utf-8-sig", errors="replace").lstrip()
        line, reason = _classify_panic(raw, root)
        if root == "md0" and index < 3 and reason:
            log.log(f"{path.name}  {reason}")
        if line:
            if root in ("md0", "disk0s1s1") and line[0] != root:
                # 较新的原机报告可能没有根卷，不能遮住较早的 ramdisk 报告。
                if uncertain < 3:
                    log.warn(f"{path.name}  Darwin 21，无法区分原机与 ramdisk，请核对时间。{line[1]}")
                uncertain += 1
                continue
            log.log(f"{path.name}  {line[0]}  {line[1]}")
            if root == "disk0s1s1":
                return
            if root == "md0":
                log.log("报告记录了 ramdisk 根卷，请核对时间是否对应本次 SSH 断线。")
                return
            if kc_mtime is not None:
                # 只比较报告内带时区的时间。文件名没有时区，复制时间也不是崩溃时间。
                header, _ = json.JSONDecoder().raw_decode(raw)
                stamp = header.get("timestamp") if isinstance(header, dict) else None
                try:
                    when = datetime.strptime(str(stamp), "%Y-%m-%d %H:%M:%S.%f %z")
                except ValueError:
                    when = None
                if when and when.timestamp() < int(kc_mtime):
                    log.warn("报告时间早于本地 boot_KC.img4 的修改时间，不能用它判断本次启动失败原因。")
                    return
            if line[0] == root and "rootvp not authenticated after mounting" in line[1]:
                log.warn("根卷已挂载，但未通过签名系统卷认证，尚未启动 launchd。"
                         "当前 N66 逐文件安装无法保留原厂 APFS 封印，重建 KC 或重复复制系统无法恢复封印。")
            return
    if root == "disk0s1s1":
        log.log("没有明确记录原机根卷的 Darwin 21 panic。请核对串口首条错误。")
    elif root == "md0":
        log.log("没有明确记录 rd=md0 的 Darwin 21 panic。卡死或强制重启可能没有留下报告。")
    else:
        log.log("没有可识别的目标 panic。未生成报告不能排除内核崩溃。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", required=True, help="已有的 N66 系统编号，例如 16-1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--panic", action="store_true", help="回到原机 iOS 后读取 panic 首行，无需 ramdisk")
    mode.add_argument("--native-panic", action="store_true",
                      help="在可配对的系统读取原机 iOS 15 panic，排除 ramdisk 和 iOS 16")
    mode.add_argument("--ramdisk-panic", action="store_true",
                      help="回到原机 iOS 后检查 Darwin 21 的 SSH ramdisk panic，保留设备上的报告")
    mode.add_argument("--check-data", action="store_true", help="在 ramdisk 只读挂载目标 Data，检查 systembag 文件状态")
    mode.add_argument("--check-native", action="store_true", help="在 ramdisk 只读检查原机 iOS 15 卷角色和 s2 的 systembag 状态")
    mode.add_argument("--native-layout", action="store_true", help="只读原机 APFS 卷角色和修改记录，不挂载、不加载 SEP")
    args = parser.parse_args()
    os.environ["REFRACT_DEVICE"] = "n66"
    from core import slots
    from core.context import Context
    from core.ramdisk import Ramdisk
    from core.slots_cli import state_path, workdir_of

    state = slots.load_state(state_path())
    slot = state["systems"].get(args.system)
    if not slot or slot["version"] != "16" or not state.get("device_id"):
        log.die("没有已绑定设备的 N66 iOS 16 系统记录")
    with TemporaryDirectory() as temp:
        if args.native_panic:
            native_panic(temp, state["device_id"], "disk0s1s1")
            return
        if args.ramdisk_panic:
            native_panic(temp, state["device_id"], "md0")
            return
        if args.panic:
            kc = Path(workdir_of(args.system), "boot_KC.img4")
            native_panic(temp, state["device_id"], f"disk1s{slot['system']}",
                         kc_mtime=kc.stat().st_mtime if kc.is_file() else None)
            return
        ctx = Context("n66-ios16", workdir=temp)
        ctx.slot = slot
        ctx.t["mounts"].update(system_b=slot["system"], data_b=slot["data"])
        ctx.t["data_protection"] = slot["config"]["data_protection"]
        rd = Ramdisk(ctx)
        try:
            if not rd.ready():
                log.die("未连接已启动的 SSH ramdisk")
            rd.verify_ramdisk()
            if rd.read_ecid_ramdisk() != state["device_id"]:
                log.die("无法确认设备与系统记录匹配")
            if args.check_native or args.native_layout:
                if (slots.content_of(state, 1), slots.content_of(state, 2)) != ("15 Sys", "15 Data"):
                    log.die("s1/s2 未记录为原机 iOS 15，停止检查")
                check_native(rd, Apfs(ctx), metadata_only=args.native_layout)
                return
            inspect_pair(ctx, Apfs(ctx))
            if args.check_data:
                check_data(rd, slot["data"], args.system, protected=ctx.t["data_protection"] == "encrypted",
                           report=True)
        except subprocess.TimeoutExpired:
            log.die("只读检查超时，未能确认挂载状态。请保留当前会话，不要重复挂载。")
        finally:
            rd.close()


if __name__ == "__main__":
    main()
