"""ARMv8.0（A8/A8X）内核里模拟用户态 LSE 原子指令（实现见 lse_emul.S）。

EL0 执行 LSE 触发未定义指令（EC=0），进 handle_uncategorized。在它的 EL0 分支入口
（cmp w9, w<UDF 常量>）跳到 cave：解码 LDADD/LDCLR/LDEOR/LDSET/LD{S,U}{MAX,MIN}/SWP/
LDAPR/CAS，用 LDAXR/STLXR 直接作用于用户地址，写回寄存器、PC+4，再走原函数尾声返回。
不是 LSE 的照旧走 SIGILL。ext=True 时再加 CASP、RCPC2（LDAPUR/STLUR）、LDRAA/LDRAB。
fp16=True 时再链进 fp16_emul.c（标量半精度、CRC32、SHA3、SHA-512、点积），在 SIGILL 之前试一次。

用户地址缺页：把 cave 里的 LL/SC 区间登记进 copyio 恢复表。原表在 __TEXT,__copyio_vectors、
无余量，所以把表搬到 cave（原表 + 1 条），并改 sleh 里引用表头/表尾的 adrp/add。

iOS 14 没有这张表，恢复地址登记在 thread->recover（locate_recover）。

挂钩点按特征定位，不写死地址：从 "Undefined kernel instruction" 的引用往后找 EL0 分支、
往前找尾声（ldur x8, [fp, #-0x28] 栈保护检查）。
"""
import json
import struct
from pathlib import Path

from core.assembly import assemble
from patches.lib.kernel import kcc
from patches.lib.kernel.image import text_refs
from patches.lib.epitaxy import isa

PANIC = b"Undefined kernel instruction: pc="
LDUR_CANARY = 0xf85d83a8            # ldur x8, [fp, #-0x28]
TABLE_ROWS = 11                     # lse_emul.S 末尾 _lse_table 的 .space 0x18 * 11


def _text(kernel):
    seg = next(s for s in kernel.segs if s["name"] == "__TEXT_EXEC")
    return seg["vm"], kernel.read(seg["vm"], seg["fs"])


def locate_recover(kernel, word, sites):
    """iOS 14：没有恢复表，copyio 把恢复地址写进 thread->recover；handle_uncategorized 内联在 sleh_synchronous 里。"""
    copy = kernel.symbols()["_copyin"]
    code = next(pc for pc in range(copy, copy - 0x1000000, -4)       # copyio.s：mrs x16,tpidr_el1; ldr x10,[x16,#r]; str x17,[x16,#r]
                if word(pc) == 0xd538d090 and (word(pc + 4) & 0xffc003ff) == 0xf940020a
                and (word(pc + 8) & 0xffc003ff) == 0xf9000211)
    recover = (word(code + 4) >> 10 & 0xfff) * 8
    hooks = [pc for site in sites for pc in range(site - 0x100, site, 4)
             if (word(pc) & 0xffe0ffff) == 0x6b00013f and (word(pc + 4) & 0xff00001f) == 0x54000001
             and word(pc + 8) == 0x52800029 and (word(pc + 12) & 0xffc003ff) == 0xf90003e9]
    if len(hooks) != 1:
        raise ValueError(f"handle_uncategorized EL0 分支定位到 {len(hooks)} 处")
    hook = hooks[0]
    back = [pc for pc in range(hook - 0x1000, hook, 4)               # b.eq hook 之前几条：ldr w8, [sp, #指令]
            if (word(pc) & 0xff00001f) == 0x54000000 and isa.branch_target(word(pc), pc) == hook]
    insn = [(word(pc) >> 10 & 0xfff) * 4 for b in back for pc in range(b - 0x18, b, 4)
            if (word(pc) & 0xffc003ff) == 0xb94003e8]
    leave = [pc - 8 for pc in range(hook - 0x1000, hook, 4)           # switch 出口：adrp x8; cbz x21; str x21, [xN, #recover]
             if (word(pc) & 0xfffffc1f) == (0xf9000015 | recover // 8 << 10) and (word(pc - 4) & 0xff00001f) == 0xb4000015
             and (word(pc - 8) & 0x9f00001f) == 0x90000008]
    if len(insn) != 1 or len(leave) != 1:
        raise ValueError(f"EL0 分支的指令/出口定位到 {len(insn)}/{len(leave)} 处")
    return dict(hook=hook, back=hook + 4, done=leave[0], cmp_reg=(word(hook) >> 16) & 31,
                recover=recover, insn=insn[0], refs=[])


def locate(kernel):
    """返回 hook/back/done/cmp_reg/table/table_end/entries/refs。"""
    s = kernel.data.find(PANIC)
    if s < 0 or kernel.data.find(PANIC, s + 1) >= 0:
        raise ValueError(f"{PANIC!r} 不存在或不唯一")
    seg = next(g for g in kernel.segs if g["fo"] <= s < g["fo"] + g["fs"])
    panic = seg["vm"] + s - seg["fo"]
    base, raw = _text(kernel)
    word = lambda va: struct.unpack_from("<I", raw, va - base)[0]
    # 每处引用都试，特征（cmp w9, wN; b.ne; mov w9, #1; str x9, [sp, #0x28]）必须恰好命中一处
    found = []
    if not any(sec["name"] == "__copyio_vectors" for g in kernel.segs for sec in g["sections"]):
        return locate_recover(kernel, word, text_refs(kernel, panic - 1))        # 这版的字符串以引号开头
    for site in text_refs(kernel, panic):
        hooks = [pc for pc in range(site, site + 0x40, 4)
                 if (word(pc) & 0xffe0ffff) == 0x6b00013f and word(pc + 4) == 0x540000a1
                 and word(pc + 8) == 0x52800029 and word(pc + 12) == 0xf90017e9]
        found += [(site, pc) for pc in hooks]
    if len(found) != 1:
        raise ValueError(f"handle_uncategorized EL0 分支定位到 {len(found)} 处")
    site, hook = found[0]
    done = next(pc for pc in range(site, site - 0x200, -4) if word(pc) == LDUR_CANARY)
    table_sec = next(sec for g in kernel.segs for sec in g["sections"]
                     if g["name"] == "__TEXT" and sec["name"] == "__copyio_vectors")
    table, size = table_sec["addr"], table_sec["size"]
    refs = []
    for pc in range(hook - 0x4000, hook + 0x4000, 4):
        w = word(pc)
        if (w & 0x9f000000) != 0x90000000:
            continue
        rd = w & 31
        for kind, target in (("base", table), ("end", table + size)):
            if w == isa.adrp(pc, target, rd) and word(pc + 4) == isa.add_lo12(target, rd):
                refs.append((pc, rd, kind))
    if not any(k == "base" for _, _, k in refs) or not any(k == "end" for _, _, k in refs):
        raise ValueError("copyio 恢复表引用没找到")
    return dict(hook=hook, back=hook + 4, done=done, cmp_reg=(word(hook) >> 16) & 31,
                table=table, table_end=table + size, entries=size // 0x18, refs=refs)


def build(kernel, data, allocate, work, ext=False, fp16=False):
    """把模拟写进 data（kernel.data 的可写副本），返回报告。allocate(kernel, size) 给 cave 地址。"""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    at = locate(kernel)
    defines = {"CMP_W": f"w{at['cmp_reg']}"}
    if "recover" in at:
        defines |= {"TH_RECOVER": hex(at["recover"]), "INSN_SP": hex(at["insn"] + 0x20)}      # +0x20：入口压栈
    if ext:
        defines["LSE_EXT"] = None
    source = Path(__file__).with_suffix(".S")
    if fp16:
        defines["FP16_EMU"] = None
        objs = kcc.compile_sources([source], work, defines)
        objs += kcc.compile_sources([source.with_name("fp16_emul.c")], work, cflags=("-fno-math-errno", "-ffixed-x18", "-Os"), fp=True)
        code, _, _ = kcc.link(objs, 0, 0, {})
        base = allocate(kernel, len(code))
        code, data_size, labels = kcc.link(objs, base, 0, {})          # adrp 按最终地址重链
        if data_size:
            raise ValueError("FP16 模拟不能有可写数据")
        labels = {k: v - base for k, v in labels.items()}
    else:
        code, labels = assemble(source, work / "lse_emul.o", defines)
        base = allocate(kernel, len(code))
    labels = {k.lstrip("_"): v for k, v in labels.items() if not k.startswith("$")}
    code = bytearray(code)
    for label, target in (("lse_exit", at["done"]), ("lse_back", at["back"])):
        if struct.unpack_from("<I", code, labels[label])[0] != isa.NOP:
            raise ValueError(label)
        struct.pack_into("<I", code, labels[label], isa.b(base + labels[label], target))
    new_table = new_end = 0
    if "recover" not in at:
        # 新恢复表：偏移相对表基址，三元组 (start, end, recover)
        new_table = base + labels["lse_table"]
        old = kernel.read(at["table"], at["entries"] * 0x18)
        rows = [tuple(at["table"] + v - new_table for v in struct.unpack_from("<3q", old, i * 0x18))
                for i in range(at["entries"])]
        rows.append(tuple(base + labels[n] - new_table for n in ("lse_ll_start", "lse_ll_end", "lse_recover")))
        room = TABLE_ROWS * 0x18
        if len(rows) * 0x18 > room:
            raise ValueError(f"恢复表 {len(rows)} 条放不进 cave（{room:#x} 字节）")
        for i, row in enumerate(rows):
            struct.pack_into("<3q", code, labels["lse_table"] + i * 0x18, *row)
        new_end = new_table + len(rows) * 0x18
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    for pc, rd, kind in at["refs"]:
        target = new_table if kind == "base" else new_end
        struct.pack_into("<II", data, kernel.offset(pc, 8), isa.adrp(pc, target, rd), isa.add_lo12(target, rd))
    struct.pack_into("<I", data, kernel.offset(at["hook"], 4), isa.b(at["hook"], base + labels["lse_entry"]))
    report = dict(hook=hex(at["hook"]), cmp_reg=at["cmp_reg"], cave=hex(base), size=len(code),
                  table=hex(new_table), table_end=hex(new_end), ext=ext, fp16=fp16,
                  refs=[hex(pc) for pc, _, _ in at["refs"]],
                  ll=[hex(base + labels["lse_ll_start"]), hex(base + labels["lse_ll_end"])])
    (work / "lse-emul.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
