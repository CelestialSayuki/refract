"""20M73 APFS / SKS inline controls for N56's 12 SEP media keys (15 sep_data 的 16 版)。

APFS 在新建/分发媒体密钥记录前调 0xfffffff006bbeef4(0, 0) 决定走新式（class-M tag 7/8/0xc）还是旧式（tag 1/2，
回调 +0x28）；12 SEP 只认旧式。15 的六处改法照搬，地址按 20M73 重新定位：
  - 三处调用改成 mov w0,#1（建记录 tag 1、分发走 +0x28、包装记录 tag 2）；
  - 20M73 新增：x5 置位时再调一次把包装记录 tag 改成 0xc/0xd，cbz w20 改成无条件跳过；
  - class-M 迁移函数入口直接返回 0。20M73 把 15 调用方的查卷/加锁/解锁/释放并进了该函数，入口返回时尚未拿锁；
  - SKS 取 volume cookie（SKS61）跳过，保留 +0x1b0 锁、+0x1a8 列表查找与错误处理。
15 的 locker 能力查询（SCRD selector 7）在 20M73 的 AppleSEPCredentialManager 里没有对应实现，不改。
在 tvOS 地址上运行（kc_expand 之前）。build(input_path, output_dir) -> report["output_kernel"]。
"""
import json
import struct
from pathlib import Path

from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import isa

MOV_W0_1 = struct.pack("<I", 0x52800020)


def _b(pc, target):
    return struct.pack("<I", isa.b(pc, target))


CONTROLS = (
    ("media_key_tag", 0xfffffff006b3ba60, "250d0294", MOV_W0_1),
    ("media_key_dispatch", 0xfffffff006b3bb40, "ed0c0294", MOV_W0_1),
    ("wrapped_media_key_tag", 0xfffffff006b3d1b4, "50070294", MOV_W0_1),
    ("wrapped_media_key_tag_v2", 0xfffffff006b3d1c8, "f4000034", _b(0xfffffff006b3d1c8, 0xfffffff006b3d1e4)),
    ("class_m_migration", 0xfffffff006b5121c, "ff8302d1fc6f04a9", bytes.fromhex("00008052c0035fd6")),
    ("volume_cookie", 0xfffffff0066887e4, "a0080054", _b(0xfffffff0066887e4, 0xfffffff0066888f8)),
)


def build(input_path, output_dir, controls=CONTROLS):
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    points = {}
    for name, address, before, after in controls:
        if kernel.read(address, len(after)).hex() != before:
            raise ValueError(f"{name}: {address:#x} 不是原始指令")
        offset = kernel.offset(address, len(after))
        data[offset:offset + len(after)] = after
        points[name] = dict(address=hex(address), before=before, after=after.hex())
    output = out / "kc.sks_data.raw"
    output.write_bytes(data)
    report = dict(points=points, locker="not present in 20M73", output_kernel=str(output.resolve()))
    (out / "sks_data.json").write_text(json.dumps(report, indent=1))
    return report
