"""将 J96 19H422 的 oscard 和 N56 固件移植到 System16。

oscard 注册监听后主动查询 AppleOscarFirmware，并继续处理 IOKit 事件和故障上报。

"""
import plistlib
import struct
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch
from patches.system.ios16.rootfs.common import personalized_preboot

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


class Oscar(SourceOverlay):
    id = "rootfs.oscar"
    feature = "core"
    note = "oscard 与 M8 固件"
    firmware = FIRMWARE
    items = (SourceItem(source="patch:oscard", dest=DAEMON, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def items_for(self, ctx):
        # 开机后用个性化 Preboot 里的目录覆盖 /usr/standalone/firmware，两处都放
        return (*self.items, *(SourceItem(source="derive:firmware", dest=dest, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
                               for dest in (self.firmware, f"{personalized_preboot(ctx)}/{self.firmware}")))

    def signing_inputs(self, ctx):
        return {"paths": [self.local_source(ctx, item) for item in self.items]}

    def derive(self, ctx, name, item):
        return str(pad(ctx) / self.firmware)

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("oscar")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(patch_cold_start((pad(ctx) / DAEMON).read_bytes()))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def launchd_edit(self, ctx, cache):
        """启动 oscard 并订阅固件加载、故障上报事件。"""
        cache["LaunchDaemons"]["/" + PLIST] = dict(plistlib.loads((pad(ctx) / PLIST).read_bytes()), RunAtLoad=True)
