"""调试：launchd 退出导致的 "initproc failed" panic 换成带用户态 pc/lr/栈回溯的 panic（见 initproc_bt.S）。"""
import struct
from pathlib import Path

from core.assembly import assemble
from patches.lib.cave import allocate_prelink
from patches.lib.kernel import Kernel

SITE = 0xfffffff0077ba800            # bl panic_with_options（"initproc failed to start"）
SOURCE = Path(__file__).with_name("initproc_bt.S")


def _bl(pc, target):
    return 0x94000000 | (((target - pc) >> 2) & 0x3ffffff)


def build(ctx, art):
    kernel = Kernel(art)
    sym = kernel.symbols()
    data = bytearray(kernel.data)
    code, labels = assemble(SOURCE, Path(ctx.wk("initproc_bt.o")))
    labels = {k.lstrip("_"): v for k, v in labels.items() if not k.startswith("$")}
    base = allocate_prelink(kernel, len(code))
    code = bytearray(code)
    for label, target in (("initproc_copyin1", sym["_copyin"]), ("initproc_copyin2", sym["_copyin"]),
                          ("initproc_panic", sym["_panic"])):
        struct.pack_into("<I", code, labels[label], _bl(base + labels[label], target))
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    o = kernel.offset(SITE, 4)
    if struct.unpack_from("<I", data, o)[0] != _bl(SITE, sym["_panic_with_options"]):
        raise ValueError("initproc panic 调用点变化")
    struct.pack_into("<I", data, o, _bl(SITE, base + labels["initproc_bt"]))
    out = ctx.wk("kc.initproc-bt.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out
