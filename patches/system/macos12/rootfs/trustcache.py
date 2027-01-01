"""macOS 系统卷静态 TrustCache（IPSW 自带，v1）+ 改写层与选中的各层（layer.Layer）的新 cdhash。"""
import importlib
import struct
import zipfile
from pathlib import Path

from core import patch
from core.context import IPSW_DIR
from patches.system.macos12.rootfs import layer, userland


def _der(buf, pos):
    """返回 (tag, 内容起点, 内容长度)。"""
    tag, n = buf[pos], buf[pos + 1]
    pos += 2
    if n & 0x80:
        k = n & 0x7F
        n = int.from_bytes(buf[pos:pos + k], "big")
        pos += k
    return tag, pos, n


def im4p_payload(data):
    _, pos, _ = _der(data, 0)                 # SEQUENCE
    for _ in range(3):                        # "IM4P"、类型、描述
        _, start, n = _der(data, pos)
        pos = start + n
    tag, start, n = _der(data, pos)
    if tag != 0x04:
        raise ValueError("IM4P 没有 payload")
    return data[start:start + n]


def stock(ctx):
    profile = ctx.t["source_profiles"][ctx.t["userland"]]
    with zipfile.ZipFile(Path(IPSW_DIR) / profile["ipsw"]) as z:
        raw = im4p_payload(z.read(f"Firmware/{profile['rootfs_entry']}.trustcache"))
    version, = struct.unpack_from("<I", raw, 0)
    count, = struct.unpack_from("<I", raw, 20)
    if version != 1 or len(raw) != 24 + count * 22:
        raise ValueError("macOS TrustCache 不是 v1")
    return raw[4:20], {raw[24 + i * 22:44 + i * 22]: raw[44 + i * 22:46 + i * 22] for i in range(count)}


def build(ctx):
    uuid, entries = stock(ctx)
    out = userland.build(ctx)
    rows = [row.split() for row in (out.parent / "macos-cdhashes.txt").read_text().splitlines()]
    for module in ("patches.system.macos12.rootfs.data_volume", "patches.system.macos12.rootfs.oobe_keyboard",
                   "patches.system.macos12.rootfs.touchid_enroll",
                   "patches.system.macos12.rootfs.akd_identity",
                   "patches.system.macos12.rootfs.hwvol",
                   "patches.system.macos12.rootfs.ble_hid"):
        # 收尾步骤装的 systembag 加载器、设置助理屏幕键盘、Touch ID 录入工具
        rows += [(cdhash, 2) for cdhash in importlib.import_module(module).build(ctx)[1]]
    for step in patch.select(ctx.t)["rootfs"]:          # 装上去的层都要进，不另列清单；没有程序的层返回空
        if isinstance(step, layer.Layer):
            rows += [(cdhash, 2) for cdhash in step.build(ctx)[1] or ()]
    for cdhash, kind in rows:
        entries[bytes.fromhex(cdhash)] = bytes([int(kind), 0])
    keys = sorted(entries)
    raw = struct.pack("<I", 1) + uuid + struct.pack("<I", len(keys)) + b"".join(k + entries[k] for k in keys)
    path = Path(ctx.wk("macos-trustcache.bin"))
    path.write_bytes(raw)
    return str(path)
