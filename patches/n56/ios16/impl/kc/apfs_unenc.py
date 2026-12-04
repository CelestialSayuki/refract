"""APFS 2142 挂 Data 卷时 panic("unencrypted data volume is not allowed")（apfs_vfsops.c:2674）。

apfs_vfsop_mount：不是特许环境（0x6b57638 返回 0）且 role==Data(0x40) 且卷 flags bit0（未加密）
时 tbnz 跳 panic。Data16 先不加密，把这条 tbnz 改成 nop。
"""
import json
import struct
from pathlib import Path

from patches.n56.shared.impl.common.macho import Kernel

SITE = 0xfffffff006b9cfb8      # tbnz w8, #0, panic
OLD, NEW = 0x37001368, 0xd503201f


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    off = kernel.offset(SITE, 4)
    if struct.unpack_from("<I", data, off)[0] != OLD:
        raise ValueError("APFS 未加密 Data 检查点变化")
    struct.pack_into("<I", data, off, NEW)
    out = work / "kc.apfs-unenc.raw"
    out.write_bytes(data)
    report = dict(site=hex(SITE), output_kernel=str(out))
    (work / "apfs-unenc.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
