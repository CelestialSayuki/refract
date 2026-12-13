"""iOS 16 trust cache：D21 16.7.16 的三份 v2 trust cache（系统卷、两个已展平的 cryptex）合并，
再并入 4K 页重签的 dyld shared cache（rootfs.dyld_cache）与 rootfs 重签的单个可执行文件（*.cdhashes）。"""
import struct
import subprocess
import uuid
import zipfile
from pathlib import Path

from patches.device.t7000.ios16.impl.rootfs.common import OUT, DYLD4K

TRUSTCACHES = ("Firmware/087-86694-044.dmg.trustcache",   # 系统卷
               "Firmware/087-86588-047.dmg.trustcache",   # SystemOS cryptex（已展平）
               "Firmware/087-86715-047.dmg.trustcache")   # AppOS cryptex（已展平）


def build(ctx):
    work = Path(ctx.wk("trustcache"))
    work.mkdir(parents=True, exist_ok=True)
    entries = {}
    with zipfile.ZipFile(ctx.ipsw_input("d21")) as z:
        for name in TRUSTCACHES:
            src, raw = work / Path(name).name, work / (Path(name).name + ".raw")
            src.write_bytes(z.read(name))
            subprocess.run([ctx.tool("img4"), "-i", str(src), "-o", str(raw)], check=True, capture_output=True)
            data = raw.read_bytes()
            version, count = struct.unpack_from("<I", data)[0], struct.unpack_from("<I", data, 20)[0]
            if version != 2 or len(data) != 24 + count * 24:
                raise ValueError(f"{name}: 不是 v2 trust cache")
            for i in range(count):
                entry = data[24 + i * 24:48 + i * 24]
                entries.setdefault(entry[:20], entry)
    lines = (DYLD4K / "cdhashes.txt").read_text().split()
    for extra in sorted(OUT.glob("*.cdhashes")):
        lines += extra.read_text().split()
    for line in lines:   # sha256、无约束类别
        key = bytes.fromhex(line)
        entries.setdefault(key, key + bytes([2, 0, 0, 0]))
    rows = [entries[k] for k in sorted(entries)]
    output = Path(ctx.wk("trustcache.ios16.raw"))
    output.write_bytes(struct.pack("<I", 2) + uuid.uuid4().bytes + struct.pack("<I", len(rows)) + b"".join(rows))
    ctx.patch_reports["trustcache"] = dict(rows=len(rows))
    return str(output)
