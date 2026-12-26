"""设备身份：ECID 直接从设备读取，不再手动填写。

两个来源：
1. DFU / 恢复模式：`irecovery -q` 输出的 `ECID: 0x...`（ramdisk 启动前读取，最可靠）。
2. SSH ramdisk 内：`ioreg -p IODeviceTree -k unique-chip-id` 输出的 `<字节>`（小端序，备用）。

绑定规则：记录里的 device_id 第一次读到时写入；之后每次读到的 ECID 必须与记录一致，
不一致则拒绝执行（可能连错了设备）。改绑只能通过 `slots rebind-device` 显式进行。
"""
from pathlib import Path
import plistlib
import re
import subprocess
import sys


class IdentityError(RuntimeError):
    pass


def iphone_usb_snapshot():
    """仅用于故障诊断。按 Mac USB 端口记录枚举实例，不读取序列号，也不用于设备绑定。"""
    if sys.platform != "darwin":
        return None
    try:
        tree = subprocess.check_output(
            ["/usr/sbin/ioreg", "-p", "IOUSB", "-w0"], stderr=subprocess.DEVNULL,
            timeout=2).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if "<class IORegistryEntry," not in tree:
        return None
    phones = {}
    for line in tree.splitlines():
        if not re.search(r"\+-o (?:iPhone|Apple Mobile Device)\b", line):
            continue
        match = re.search(r"@([0-9a-fA-F]+)\s+<class [^,]+, id (0x[0-9a-fA-F]+),", line)
        if not match:
            return None
        phones[match[1]] = match[2]
    return phones


def describe_iphone_usb(before, after):
    if before is None or after is None:
        return "USB 枚举信息不可用"
    if len(before) != 1:
        return "操作前未能唯一识别 iPhone，无法比较 USB 枚举"
    port, instance = next(iter(before.items()))
    if port not in after:
        return "原 USB 端口已看不到 iPhone"
    if after[port] != instance:
        return "原 USB 端口的枚举实例已更换"
    return "原 USB 枚举实例仍在，不能据此确认设备有响应"


def usb_connection():
    """本机 USB 上 Apple 设备的枚举标识，断开重连后会变。无需访问设备。"""
    if sys.platform == "darwin":
        try:
            raw = subprocess.check_output(
                ["/usr/sbin/ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l", "-w0", "-d", "1"],
                stderr=subprocess.DEVNULL, timeout=2)
            devices = plistlib.loads(raw)
        except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException):
            return []
        return sorted(f"{device['IORegistryEntryID']}:{device.get('sessionID', '')}"
                      for device in devices
                      if device.get("idVendor") == 0x05AC and "IORegistryEntryID" in device)
    if sys.platform.startswith("linux"):
        devices = []
        for path in Path("/sys/bus/usb/devices").glob("*"):
            try:
                if (path / "idVendor").read_text().strip() == "05ac":
                    devices.append(f"{path.name}:{(path / 'devnum').read_text().strip()}:{path.stat().st_ino}")
            except OSError:
                continue
        return sorted(devices)
    return []


def normalize_ecid(value):
    """统一为 16 位小写十六进制（不带 0x）。"""
    text = str(value).strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if not re.fullmatch(r"[0-9a-f]{1,16}", text):
        raise IdentityError(f"ECID 格式不对: {value!r}")
    return f"{int(text, 16):016x}"


def parse_irecovery(text):
    """从 `irecovery -q` 的输出取 ECID。没有就返回 None。"""
    match = re.search(r"ECID:\s*(0x[0-9a-fA-F]+|[0-9a-fA-F]+)", text or "")
    return normalize_ecid(match.group(1)) if match else None


def parse_ioreg_chip_id(text):
    """从 `ioreg -p IODeviceTree -k unique-chip-id` 的输出取 ECID（字节为小端序）。"""
    match = re.search(r"unique-chip-id[^<\n]*<([0-9a-fA-F ]+)>", text or "")
    if not match:
        return None
    try:
        raw = bytes.fromhex(match.group(1).replace(" ", ""))
    except ValueError as exc:
        raise IdentityError(f"unique-chip-id 不是完整字节: {exc}") from exc
    if not 1 <= len(raw) <= 8:
        raise IdentityError(f"unique-chip-id 长度异常: {len(raw)} 字节")
    return f"{int.from_bytes(raw, 'little'):016x}"


def bind(state, ecid):
    """把读到的 ECID 与记录对齐。返回 (新 state, 结论)。

    结论：'bound'（首次绑定）或 'match'（一致）。不一致抛出 IdentityError。
    """
    ecid = normalize_ecid(ecid)
    recorded = state.get("device_id")
    if not recorded:
        return {**state, "device_id": ecid}, "bound"
    if normalize_ecid(recorded) != ecid:
        raise IdentityError(
            f"设备不一致：记录的设备为 {recorded}，当前连接的是 {ecid}。"
            "确认是另一台设备后，用 `slots rebind-device` 改绑。")
    return state, "match"
