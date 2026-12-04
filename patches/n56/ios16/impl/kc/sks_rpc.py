"""20M73 modern SKS -> 12 v0 wrapper bridge.

Hooks the modern encoder sites in sks_contract.MODERN to the sks_rpc.S wrappers (one cave in unclaimed
__PLK_TEXT_EXEC padding). 20M73 removed the file v0 bodies (SKS 9/16): the 19H422 ones are copied after the
wrappers, their external branch/adrp targets mapped through same-op 15/16 bodies (sks_contract.ALIGN).
Runs on tvOS addresses, i.e. before kc_expand. build(input_path, output_dir) -> report["output_kernel"].
"""
import difflib
import hashlib
import json
from pathlib import Path

import capstone

from patches.n56.shared.impl.common.macho import Kernel
from patches.n56.shared.impl.kc.sn2400.port import relocate_code
from .sep_support import allocate, assemble_sep, fix_call, put_branch
from .sks_contract import ALIGN, BUILD, MODERN, STOCK, V0, V0_DONOR

REPO = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
DONOR = REPO / "ipsw/cache/derived/ios15-19H422/j96/kernel.raw"
MASK = (1 << 64) - 1


def _refs(kernel, lo, hi):
    """函数外引用按出现顺序：('b', 目标) / ('d', adrp 页 + 消费者偏移)。"""
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    md.detail = True
    out, pages = [], {}
    for i in md.disasm(kernel.read(lo, hi - lo), lo):
        ops = i.operands
        if i.mnemonic in ("b", "bl") and not lo <= ops[0].imm & MASK < hi:
            out.append(("b", ops[0].imm & MASK))
        elif i.mnemonic == "adrp":
            pages[ops[0].reg] = ops[1].imm & MASK
        elif i.mnemonic == "add" and len(ops) == 3 and ops[1].reg in pages and ops[2].type == capstone.CS_OP_IMM:
            out.append(("d", pages.pop(ops[1].reg) + ops[2].imm))
        elif len(ops) >= 2 and ops[-1].type == capstone.CS_OP_MEM and ops[-1].mem.base in pages:
            out.append(("d", pages.pop(ops[-1].mem.base) + ops[-1].mem.disp))
    return out


def donor_map(donor, kernel):
    """19H422 外部地址 -> 20M73：同操作的函数对按引用序列对齐，只收唯一对应。"""
    votes = {}
    for old, new in ALIGN:
        a, b = _refs(donor, *old), _refs(kernel, *new)
        sm = difflib.SequenceMatcher(None, [x[0] for x in a], [x[0] for x in b], autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                for x, y in zip(a[i1:i2], b[j1:j2]):
                    if x[0] == y[0]:
                        votes.setdefault(x[1], set()).add(y[1])
    return {k: v.pop() for k, v in votes.items() if len(v) == 1}


def adapt(kernel, work):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    for name, address in MODERN.items():
        if kernel.read(address, 16) != STOCK[name]:
            raise ValueError(f"SKS {BUILD} modern encoder is not the stock entry: {name}")
    code, labels = assemble_sep(Path(__file__).with_suffix(".S"), work)
    code = bytearray(code)
    donor = Kernel(DONOR)
    bodies = {op: donor.read(lo, hi - lo) for op, (lo, hi) in V0_DONOR.items()}
    size = len(code) + sum(len(b) for b in bodies.values())
    base = allocate(kernel, size)
    mapping = donor_map(donor, kernel)
    v0 = dict(V0)
    cursor = base + len(code)
    for op, (lo, hi) in V0_DONOR.items():
        def remap(va, lo=lo, hi=hi, at=cursor):
            if lo <= va < hi:
                return at + va - lo
            return mapping[va]
        moved, _ = relocate_code(bodies[op], lo, remap)
        code += moved
        v0[op] = cursor
        cursor += len(moved)
    installed = [name for name in MODERN if v0[name.rsplit("_", 1)[0]] is not None]
    for name in installed:
        fix_call(code, labels, "call_" + name, base, v0[name.rsplit("_", 1)[0]], link=name != "sks61_v1")
    data = bytearray(kernel.data)
    offset = kernel.offset(base, len(code))
    data[offset:offset + len(code)] = code
    edits = []
    for name in installed:
        address = MODERN[name]
        before = kernel.read(address, 4)
        put_branch(data, kernel, address, base + labels[name])
        edits.append(dict(name=name, address=hex(address), before=before.hex(),
                          after=bytes(data[kernel.offset(address, 4):kernel.offset(address, 4) + 4]).hex(),
                          target=hex(base + labels[name])))
    report = dict(build=BUILD, installed=installed, pending=[n for n in MODERN if n not in installed],
                  edits=edits, labels={n: hex(base + labels[n]) for n in MODERN},
                  v0={k: hex(v) if v else None for k, v in v0.items()},
                  cave=dict(address=hex(base), size=len(code), sha256=hashlib.sha256(code).hexdigest()))
    work.joinpath("sks_rpc.report.json").write_text(json.dumps(report, indent=2) + "\n")
    return bytes(data), report


def build(input_path, output_dir):
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    data, report = adapt(Kernel(input_path), out)
    output = out / "kc.sks_rpc.raw"
    output.write_bytes(data)
    report["output_kernel"] = str(output.resolve())
    return report
