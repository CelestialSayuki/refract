"""Offline byte/instruction checks for the 20M73 SEP stage (endpoint + credential)."""
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from .sep_contract import CALLS, HOOKS, LOG, SKS_INIT
from .sep_credential import POINTS as ACM_POINTS
from .sep_support import MASK, branch


def decode(raw, address):
    md = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    md.detail = True
    ins = list(md.disasm(raw, address))
    if sum(i.size for i in ins) != len(raw):
        raise ValueError(f"SEP incomplete instruction decode at {address:#x}")
    return ins


def verify(before, after, report, work=None):
    allowed, listing, checked = [], [], []
    ep = report["endpoint"]
    labels = {name: int(value, 16) for name, value in ep["labels"].items()}

    def jump(name, address, target, link=False, cave_side=False):
        i = decode(after.read(address, 4), address)[0]
        if i.mnemonic != ("bl" if link else "b") or i.operands[0].imm & MASK != target:
            raise ValueError(f"SEP decoded branch mismatch: {name}")
        if after.read(address, 4) != struct.pack("<I", branch(address, target, link)):
            raise ValueError(f"SEP encoded branch mismatch: {name}")
        if not cave_side:
            allowed.append((address, 4))  # cave-side words are inside the cave range
        checked.append(name)
        listing.append(f"{name}: {address:#x} {i.mnemonic} {i.op_str}")

    jump("sks_init", SKS_INIT, labels["sks_init"])
    for name, hook in HOOKS.items():
        jump(name, hook, labels[name])
    for name, target in CALLS.items():
        jump(name, labels[name], target, True, cave_side=True)
    jump("irq_resume", labels["sep_irq_resume"], HOOKS["sep_legacy_irq"] + 4, cave_side=True)
    jump("services_resume", labels["sep_services_resume"], HOOKS["sep_legacy_services"] + 4,
         cave_side=True)
    jump("stage_log", labels["sep_stage_log"], LOG, cave_side=True)

    adr, add = decode(after.read(labels["sks_callback"], 8), labels["sks_callback"])
    if (adr.mnemonic, add.mnemonic) != ("adrp", "add"):
        raise ValueError("SEP callback materialization mismatch")
    count = decode(after.read(labels["sep_service_count"], 4), labels["sep_service_count"])[0]
    if count.mnemonic != "add" or count.op_str != f"x21, x20, #{5 * 12:#x}":
        raise ValueError("SEP publisher must publish five records, never SBIO")

    for name, address, _, word in ACM_POINTS:
        if after.read(address, 4) != struct.pack("<I", word):
            raise ValueError(f"SEP credential mismatch: {name}")
        allowed.append((address, 4))

    cave, size = int(ep["code"], 16), ep["code_size"]
    if any(before.read(cave, size)):
        raise ValueError("SEP cave was not zero in the original input")
    if any(cave < hi and lo < cave + size for lo, hi, _ in before.claims()):
        raise ValueError("SEP cave overlaps a claimed object")
    allowed.append((cave, size))
    # Code ends at the service tables; the rest is data and log strings.
    ins = decode(after.read(cave, labels["services_4k"] - cave), cave)
    if work:
        Path(work, "sep-endpoint.disassembly.txt").write_text("\n".join(
            f"{i.address:#x} {bytes(i.bytes).hex()} {i.mnemonic:8} {i.op_str}" for i in ins) + "\n")
    operands = [i.op_str for i in ins]
    for op in ("x9, [x21, #0x100]", "x0, [x19, #0x158]", "x22, [x19, #0x148]", "x20, [x19, #0x150]"):
        if op not in operands:
            raise ValueError(f"SEP generated 20M73 field access missing: {op}")
    if "x9, [x21, #0xa8]" in operands:
        raise ValueError("iOS14 transport field leaked into 20M73 bridge")

    # Only the allowlisted ranges may differ; everything else (kext metadata,
    # relocation table, Touch ID/Mesa) must stay byte-identical.
    if len(before.data) != len(after.data):
        raise ValueError("SEP KC length changed")
    ranges = sorted((before.offset(va, n), before.offset(va, n) + n) for va, n in allowed)
    cursor = changed = 0
    for lo, hi in ranges:
        if lo < cursor:
            raise ValueError("overlapping SEP write ranges")
        if before.data[cursor:lo] != after.data[cursor:lo]:
            raise ValueError(f"SEP modified non-allowlisted bytes before file offset {lo:#x}")
        changed += sum(a != b for a, b in zip(before.data[lo:hi], after.data[lo:hi]))
        cursor = hi
    if before.data[cursor:] != after.data[cursor:]:
        raise ValueError("SEP modified bytes after its allowlist")
    if work:
        Path(work, "sep-hook-disassembly.txt").write_text("\n".join(listing) + "\n")
    return dict(status="passed", decoded_branches=len(checked),
        callback="adrp/add verified", service_count=5, sbio_published=False,
        writes=len(allowed), changed_bytes=changed, outside_allowlist_unchanged=True,
        cave_claims_checked=True, runtime_validation=False)
