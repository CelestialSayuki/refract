"""调试：EL0 未定义指令直接 panic 并带 pc/lr/指令字（handle_uncategorized 的 bl exception_triage 改走桩）。

macOS 用户态在 A8 上碰到没改写/没模拟的指令时，launchd 只留下 "initproc failed ... namespace 2 subcode 0x4"。
定位完就从 ports 拿掉。
"""
import struct
from pathlib import Path

from core.assembly import assemble
from patches.lib.cave import allocate_prelink
from patches.lib.kernel import Kernel

TRIAGE = 0xfffffff00716ada0
SITES = (0xfffffff00728c84c,)
SOURCE = Path(__file__).with_name("sigill_log.S")


def _b(pc, target, link=False):
    return (0x94000000 if link else 0x14000000) | (((target - pc) >> 2) & 0x3ffffff)


def build(ctx, art):
    kernel = Kernel(art)
    data = bytearray(kernel.data)
    code, labels = assemble(SOURCE, Path(ctx.wk("sigill_log.o")))
    labels = {k.lstrip("_"): v for k, v in labels.items() if not k.startswith("$")}
    base = allocate_prelink(kernel, len(code))
    code = bytearray(code)
    struct.pack_into("<I", code, labels["sigill_panic"],
                     _b(base + labels["sigill_panic"], kernel.symbols()["_panic"], link=True))
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    for site in SITES:
        o = kernel.offset(site, 4)
        if struct.unpack_from("<I", data, o)[0] != _b(site, TRIAGE, link=True):
            raise ValueError(f"SIGILL 调用点变化 {site:#x}")
        struct.pack_into("<I", data, o, _b(site, base + labels["sigill_log"], link=True))
    out = ctx.wk("kc.sigill-log.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out
