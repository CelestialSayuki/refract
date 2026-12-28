"""AppleARMPMU 采样函数（0x5f9d5bc，UserEventAgent 经 user client 调用）取样本数组第 0 项不判空，
N56 上拿到 NULL 直接 data abort（第 19 轮 far=0）。补判空：NULL 时释放数组 x23，
走原函数的“无样本”出口（0x5f9d7f4：释放结果数组并返回 NULL，调用方 cbz 处理）。
"""
from pathlib import Path

from core.assembly import assemble_labels
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Editor, Kernel, write_output
from patches.lib.epitaxy import isa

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
    ed = Editor(Kernel(input_path))
    src = work / "pmu_null.S"
    src.write_text(SOURCE)
    code, labels = assemble_labels(src, work)
    base = allocate_prelink(ed.kernel, len(code))
    isa.fix(code, labels, "w_resume", base, RESUME, isa.b)
    isa.fix(code, labels, "w_empty", base, EMPTY, isa.b)
    ed.place(base, code)
    ed.write(SITE, OLD, isa.b(SITE, base + labels["w"]))
    return dict(caves=ed.caves, output_kernel=write_output(work, "kc.pmu-null.raw", ed.data))
