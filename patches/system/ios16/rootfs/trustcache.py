"""iOS 16 trust cache：用户态镜像（N56/N61 是 8 Plus，J81 是 iPad 5）的三份 v2 trust cache（系统卷、两个已展平的 cryptex）合并，
再并入各步骤换进系统卷的程序和 4K 页重签的共享缓存。"""
import struct
import subprocess
import uuid
import zipfile
from pathlib import Path

from patches.shared.rootfs.trustcache import collect
from patches.system.ios16.rootfs.common import source


def build(ctx):
    work = Path(ctx.wk("trustcache"))
    work.mkdir(parents=True, exist_ok=True)
    entries, src_image = {}, source(ctx)
    with zipfile.ZipFile(ctx.ipsw_input(src_image.profile)) as z:
        for name in src_image.trustcaches:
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
    for row in collect(ctx):                            # 无约束类别
        digest = bytes.fromhex(row["cdhash"])
        entries.setdefault(digest, digest + bytes([row["hash_type"], 0, 0, 0]))
    rows = [entries[k] for k in sorted(entries)]
    output = Path(ctx.wk("trustcache.ios16.raw"))
    output.write_bytes(struct.pack("<I", 2) + uuid.uuid4().bytes + struct.pack("<I", len(rows)) + b"".join(rows))
    ctx.patch_reports["trustcache"] = dict(rows=len(rows))
    return str(output)
