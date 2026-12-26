"""将 J96 19H422 的 oscard 和 N56 固件移植到 System16。

oscard 注册监听后主动查询 AppleOscarFirmware，并继续处理 IOKit 事件和故障上报。

"""
import plistlib
import struct
from pathlib import Path

from core.patch import Patch
from patches.system.ios16.impl.rootfs.common import personalized_preboot, put, sign, source, system
from patches.lib.epitaxy import isa

FIRMWARE = "usr/standalone/firmware/oscar/coremotion-oscar2-iphone7.image"
DAEMON = "usr/libexec/oscard"
PLIST = "System/Library/LaunchDaemons/com.apple.oscard.plist"

# 19H422 oscard 的 __TEXT 文件偏移。
TEXT_SECTION = 0xB0
TEXT_START = 0x2398
MAIN_DISPATCH = 0x2984
FIND_FIRMWARE = 0x2F64  # 原 XPC listener，查找并处理 AppleOscarFirmware。
DISPATCH_MAIN = 0x3824


def _branch(source, destination, *, link=False):
    return struct.pack("<I", (isa.bl if link else isa.b)(source, destination))


def patch_cold_start(source):
    data = bytearray(source)
    name, segment, address, size, offset = struct.unpack_from("<16s16sQQI", data, TEXT_SECTION)
    if (name.rstrip(b"\0"), segment.rstrip(b"\0"), address, size, offset) != (
            b"__text", b"__TEXT", 0x100000000 + TEXT_START, 0x11F8, TEXT_START):
        raise ValueError("oscard 的 __text 与 19H422 布局不匹配")
    if data[MAIN_DISPATCH:MAIN_DISPATCH + 4] != _branch(MAIN_DISPATCH, DISPATCH_MAIN, link=True):
        raise ValueError("oscard 主循环调用点不匹配")

    # 用 __text 前的对齐空间，保留原有函数地址和主循环的栈帧。
    stub = TEXT_START - 8
    if any(data[stub:TEXT_START]):
        raise ValueError("oscard 的启动桩空间已占用")
    data[stub:TEXT_START] = _branch(stub, FIND_FIRMWARE, link=True) + _branch(stub + 4, DISPATCH_MAIN)
    data[MAIN_DISPATCH:MAIN_DISPATCH + 4] = _branch(MAIN_DISPATCH, stub)
    struct.pack_into("<QQI", data, TEXT_SECTION + 32, address - 8, size + 8, stub)
    return data


def pad(ctx):
    """同芯片 iPad 的 15.8.8 系统卷：原机就是 iPad 的用原机的。"""
    return Path(ctx.mount_rootfs("j96" if "rootfs_entry" in ctx.t["source_profiles"].get("j96", {}) else ctx.native))


def _extract(root, firmware):
    return {f: (root / f).read_bytes() for f in (DAEMON, firmware)}


def _boot_job(data):
    config = plistlib.loads(data)
    config["RunAtLoad"] = True
    return config


def job(root):
    """启动 oscard 并订阅固件加载、故障上报事件。root：带 oscard 的 iPad 15.8.8 系统卷。"""
    return _boot_job((root / PLIST).read_bytes())


def build(root, out_dir, firmware=FIRMWARE):
    """root：带 oscard 的 iPad 15.8.8 系统卷。"""
    out = out_dir / "oscar"
    out.mkdir(parents=True, exist_ok=True)
    files = _extract(root, firmware)
    (out / "oscard").write_bytes(patch_cold_start(files[DAEMON]))
    (out / Path(firmware).name).write_bytes(files[firmware])
    cdhash = sign(out / "oscard")
    (out_dir / "oscar.cdhashes").write_text(cdhash + "\n")
    return cdhash


def deploy(ctx, rd, mnt, out, firmware=FIRMWARE):
    out = out / "oscar"
    # iOS 16 开机后用个性化 Preboot 里的目录覆盖 /usr/standalone/firmware，两处都放。
    for dest in (firmware, f"{personalized_preboot(ctx)}/{firmware}"):
        put(rd, out / Path(firmware).name, f"{mnt}/{dest}", 0o644)
    put(rd, out / "oscard", f"{mnt}/{DAEMON}")


class Oscar(Patch):
    id = "rootfs.oscar"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "oscard 与 M8 固件"

    def apply(self, ctx, art=None):
        out = source(ctx).out
        ctx.patch_reports[self.id] = build(pad(ctx), out)
        deploy(ctx, ctx.ssh, system(ctx), out)
