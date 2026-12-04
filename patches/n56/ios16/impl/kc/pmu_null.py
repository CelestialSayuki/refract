"""AppleARMPMU 采样函数（0x5f9d5bc，UserEventAgent 经 user client 调用）取样本数组第 0 项不判空，
N56 上拿到 NULL 直接 data abort（第 19 轮 far=0）。补判空：NULL 时释放数组 x23，
走原函数的“无样本”出口（0x5f9d7f4：释放结果数组并返回 NULL，调用方 cbz 处理）。
"""
import json
import struct
from pathlib import Path

from core.assembly import assemble
from patches.n56.shared.impl.common.macho import Kernel
from .sep_support import allocate, branch

SITE = 0xfffffff005f9d704          # mov x24, x0（getObject 之后）
OLD = 0xaa0003f8
RESUME, EMPTY = 0xfffffff005f9d708, 0xfffffff005f9d7f4

SOURCE = """
.text
.p2align 2
.globl _w
_w:
    cbz x0, 1f
    mov x24, x0
.globl _w_resume
_w_resume:
    nop
1:  ldr x8, [x23]
    ldr x8, [x8, #0x28]
    mov x0, x23
    blr x8
.globl _w_empty
_w_empty:
    nop
"""


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    src = work / "pmu_null.S"
    src.write_text(SOURCE)
    code, labels = assemble(src, work / "pmu_null.o")
    labels = {k.lstrip("_"): v for k, v in labels.items()}
    code = bytearray(code)
    base = allocate(kernel, len(code))
    data = bytearray(kernel.data)
    if struct.unpack_from("<I", data, kernel.offset(SITE, 4))[0] != OLD:
        raise ValueError("AppleARMPMU 补丁点变化")
    for label, dest in (("w_resume", RESUME), ("w_empty", EMPTY)):
        struct.pack_into("<I", code, labels[label], branch(base + labels[label], dest))
    struct.pack_into("<I", data, kernel.offset(SITE, 4), branch(SITE, base + labels["w"]))
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    out = work / "kc.pmu-null.raw"
    out.write_bytes(data)
    report = dict(cave=hex(base), output_kernel=str(out))
    (work / "pmu-null.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
