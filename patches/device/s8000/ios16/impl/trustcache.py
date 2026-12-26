"""保留 D21 的三份原厂 v2 条目，按选择加入机型表、图形和触控组件。"""
import hashlib
import struct
import tempfile
import uuid
import zipfile
from pathlib import Path

from core import log
from core.tools import run
from patches.device.n66.ios16.impl.rootfs import actuator, agx, backboardd, camera, radio, telephony
from patches.device.s8000.impl.inputs import components_for, extract

CACHES = {"StaticTrustCache": "OS", "Cryptex1,SystemTrustCache": "Cryptex1,SystemOS",
          "Cryptex1,AppTrustCache": "Cryptex1,AppOS"}


def merge(caches, *, n66_telephony=False, n66_radio=False, n66_agx=False, n66_backboardd=False,
          n66_actuator=False, n66_camera=False):
    entries = {}
    for name, data in caches:
        if len(data) < 24:
            raise ValueError(f"{name} 头部不完整")
        version, count = struct.unpack_from("<I16xI", data)
        if version != 2 or not count or len(data) != 24 + 24 * count:
            raise ValueError(f"{name} 不是有效的 v2 TrustCache")
        for offset in range(24, len(data), 24):
            row = data[offset:offset + 24]
            if entries.setdefault(row[:20], row) != row:
                raise ValueError(f"{name} 有相同 cdhash 但属性不同的条目")
    for selected, module, attrs, label in (
            (n66_telephony, telephony, b"\x02\0\0\0", ".05 子缓存"),
            (n66_radio, radio, b"\x02\0\0\0", ".31 子缓存"),
            (n66_backboardd, backboardd, b"\x02\0\x01\0", "backboardd"),
            (n66_actuator, actuator, b"\x02\0\x02\0", "VirtualAudio"),
            *((n66_camera, cache, b"\x02\0\0\0", cache.FILE) for cache in camera.CACHES)):
        if not selected:
            continue
        original = bytes.fromhex(module.STOCK_CDHASH)
        patched = bytes.fromhex(module.PATCHED_CDHASH)
        if original not in entries or entries[original][20:] != attrs:
            raise ValueError(f"缺少 D21 20H392 原厂 {label} 条目或属性不符")
        row = patched + entries[original][20:]
        if entries.setdefault(patched, row) != row:
            raise ValueError(f"N66 {label} 条目属性冲突")
    plugins = {agx.NAME: agx.CDHASH} if n66_agx else {}
    if n66_camera:
        plugins.update({name: row[1] for name, row in camera.PLUGINS.items()})
    for name, cdhash in plugins.items():
        key = bytes.fromhex(cdhash)
        row = key + bytes([2, 0, 0, 0])
        if entries.setdefault(key, row) != row:
            raise ValueError(f"{name} 条目属性冲突")
    rows = b"".join(entries[key] for key in sorted(entries))
    identifier = uuid.UUID(bytes=hashlib.sha256(rows).digest()[:16], version=4)
    return struct.pack("<I16sI", 2, identifier.bytes, len(entries)) + rows


def build(ctx):
    profile = ctx.t["source_profiles"]["d21"]
    paths = {key: f"Firmware/{profile['entries'][image]}.trustcache" for key, image in CACHES.items()}
    caches = []
    try:
        with zipfile.ZipFile(ctx.ipsw_input("d21")) as archive, tempfile.TemporaryDirectory() as tmp:
            items = components_for(archive, dict(profile, entries=paths))
            for key, item in items.items():
                src = Path(tmp, key + ".im4p")
                raw = src.with_suffix(".raw")
                extract(archive, item, src)
                run([ctx.tool("img4"), "-i", str(src), "-o", str(raw)])
                caches.append((key, raw.read_bytes()))
        selected = {p.id for p in ctx.patch_plan["rootfs"]}
        data = merge(caches, n66_telephony=telephony.PATCH_ID in selected, n66_agx=agx.PATCH_ID in selected,
                     n66_radio=radio.PATCH_ID in selected and "rootfs.n66_baseband" in selected,
                     n66_backboardd=backboardd.PATCH_ID in selected,
                     n66_actuator=actuator.PATCH_ID in selected, n66_camera=camera.PATCH_ID in selected)
    except (KeyError, ValueError, OSError, zipfile.BadZipFile) as exc:
        log.die(f"D21 TrustCache 构建失败：{exc}")
    output = Path(ctx.wk("trustcache.ios16.raw"))
    output.write_bytes(data)
    count = (len(data) - 24) // 24
    ctx.patch_reports["trustcache"] = {"rows": count}
    log.log(f"D21 系统与两个 Cryptex 的 TrustCache 合并后共 {count} 条")
    return str(output)
