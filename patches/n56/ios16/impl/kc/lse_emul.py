"""A8 上模拟 iOS 16 用户态的 LSE 原子指令（libdispatch/libsystem_* 无条件内联了 ARMv8.1 LSE）。

EL0 执行 LSE 触发未定义指令（EC=0），进 handle_uncategorized。在它的 EL0 分支入口
（0x...bc3e8，cmp w9,w21）跳到 cave：解码 LDADD/LDCLR/LDEOR/LDSET/LD{S,U}{MAX,MIN}/SWP/
LDAPR/CAS（不含 CASP），用 LDAXR/STLXR 直接作用于用户地址，写回寄存器、PC+4，再走原函数尾声返回。
不是 LSE 的照旧走 SIGILL。

用户地址缺页：把 cave 里的 LL/SC 区间登记进 copyio 恢复表。原表在 __TEXT,__copyio_vectors，
10 条、无余量，所以把表搬到 cave（原 10 条 + 1 条），并改 sleh 里 6 处 adrp/add 引用。
"""
import json
import struct
from pathlib import Path

from core.assembly import assemble
from patches.n56.shared.impl.common.macho import Kernel
from .sep_support import allocate, branch

HOOK = 0xfffffff0072bc3e8          # cmp w9, w21（EL0 分支）
HOOK_WORD = 0x6b15013f
BACK = 0xfffffff0072bc3ec          # b.ne ...（原分支）
DONE = 0xfffffff0072bc37c          # 尾声：栈保护检查 + ret
TABLE = 0xfffffff00703aa80
TABLE_END = 0xfffffff00703ab70
ENTRIES = 10
# (adrp 地址, 寄存器, 指向) ；add 紧跟 adrp
REFS = [(0xfffffff0072bb458, 11, "base"), (0xfffffff0072bb460, 21, "end"),
        (0xfffffff0072bb474, 24, "base"), (0xfffffff0072bb5cc, 11, "base"),
        (0xfffffff0072bb654, 8, "base"), (0xfffffff0072bb7bc, 8, "base")]


def adrp(pc, rd, target):
    pages = ((target & ~0xfff) - (pc & ~0xfff)) >> 12
    if not -(1 << 20) <= pages < (1 << 20):
        raise ValueError("adrp range")
    return 0x90000000 | ((pages & 3) << 29) | (((pages >> 2) & 0x7ffff) << 5) | rd


def add_imm(rd, target):
    return 0x91000000 | ((target & 0xfff) << 10) | (rd << 5) | rd


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    word = lambda va: struct.unpack_from("<I", data, kernel.offset(va, 4))[0]
    if word(HOOK) != HOOK_WORD:
        raise ValueError("handle_uncategorized EL0 入口变化")
    for pc, rd, kind in REFS:
        want = TABLE if kind == "base" else TABLE_END
        if (word(pc), word(pc + 4)) != (adrp(pc, rd, want), add_imm(rd, want)):
            raise ValueError(f"copyio 恢复表引用变化 @ {pc:#x}")
    code, labels = assemble(Path(__file__).with_suffix(".S"), work / "lse_emul.o")
    labels = {k.lstrip("_"): v for k, v in labels.items() if not k.startswith("$")}
    base = allocate(kernel, len(code))
    code = bytearray(code)
    for label, target in (("lse_done", DONE), ("lse_back", BACK)):
        at = labels[label]
        if struct.unpack_from("<I", code, at)[0] != 0xd503201f:
            raise ValueError(label)
        struct.pack_into("<I", code, at, branch(base + at, target))
    # 新恢复表：偏移相对表基址，三元组 (start, end, recover)
    new_table = base + labels["lse_table"]
    old = kernel.read(TABLE, ENTRIES * 0x18)
    rows = []
    for i in range(ENTRIES):
        s, e, r = struct.unpack_from("<3q", old, i * 0x18)
        rows.append(tuple(TABLE + v - new_table for v in (s, e, r)))
    rows.append(tuple(base + labels[n] - new_table for n in ("lse_ll_start", "lse_ll_end", "lse_recover")))
    for i, row in enumerate(rows):
        struct.pack_into("<3q", code, labels["lse_table"] + i * 0x18, *row)
    new_end = new_table + len(rows) * 0x18
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    for pc, rd, kind in REFS:
        target = new_table if kind == "base" else new_end
        struct.pack_into("<II", data, kernel.offset(pc, 8), adrp(pc, rd, target), add_imm(rd, target))
    struct.pack_into("<I", data, kernel.offset(HOOK, 4), branch(HOOK, base + labels["lse_entry"]))
    out = work / "kc.lse.raw"
    out.write_bytes(data)
    report = dict(cave=hex(base), size=len(code), table=hex(new_table), table_end=hex(new_end),
                  ll=[hex(base + labels["lse_ll_start"]), hex(base + labels["lse_ll_end"])],
                  output_kernel=str(out))
    (work / "lse-emul.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
