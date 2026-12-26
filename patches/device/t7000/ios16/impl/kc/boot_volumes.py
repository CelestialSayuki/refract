#!/usr/bin/env python3
"""J42d 20M73 and J71s 20H392 APFS 2142.140.9 explicit System/Data selection, independent of KPF.

Offline APIs: apply(path_or_kernel) -> (bytearray, report),
build(path, output_directory) -> report, verify_after(source, data, report).
Only the fstab role-lookup MOV and a separate executable padding cave change.
No snapshot rename, SSV/livefs, remount, seal or fakefs policy is implemented.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import struct

from patches.lib.kernel import Kernel

APFS = "com.apple.filesystems.apfs"
VERSION = "2142.140.9"
PROPERTY = b"vol.fs_spec\0"
CAVE_SIZE = 80

# Measured in the tvOS 16.6 20M73 (J42d) APFS __TEXT_EXEC, NOT the iOS 15 VAs.
# fstab was recompiled: 0xec entries, DT node in x25, fs_spec entry in x28.
OFFSETS = {"fstab": 0x8E978, "hook": 0x8EEC4, "get_property": 0x296AC,
           "role_lookup": 0x29270, "ready": 0x8EE0C, "error": 0x8ED9C}
REGION_SIZES = {"fstab": 0x6FC, "get_property": 0x100, "role_lookup": 0x60}
# Exact hashes of the unpatched bytes; identical in j42d and KPlooshed kernels.
# Unknown layouts and pre-existing conflicts fail.
PROFILES = {
    0xFFFFFFF006B2E000: ("tvos16-20M73-j42d", {
        "fstab": "289cd11da22c51ae2588f4875f4dc722888bccc3a8aae5b26bee9ce33449c63f",
        "get_property": "00226625befccbc3d91c2ab50720fc7ff509a8c2dced19e0cca625492d2c7b60",
        "role_lookup": "a52cc542690acec4857973dc6c7d751c8ce5dc61b5b403826df2f53f3bf0c3c2",
    }),
    0xFFFFFFF00654B000: ("ios16-20H392-j71s", {
        "fstab": "77243dec102bb89c9c191e8d44cf91feebb8cb29aa4b16d9db8420f55dd36f78",
        "get_property": "ed339d925bef68758bd162aa9db34069a2ba0012870dd6b74c1d8ccf22b1dfd4",
        "role_lookup": "a2b8f6255b18c9d77ed6186cd16f9ec19bf77c028c845a2d9a09e2940f97e034",
    }),
}
# The fstab entry format, argument registers and relative branch exits match.
# Select explicitly so the default J42d port still rejects every other image.
BUILDS = {
    "20M73": (0xFFFFFFF006B2E000, 0xF80B0, OFFSETS),
    "20H392": (0xFFFFFFF00654B000, 0x100708, {
        "fstab": 0x95014, "hook": 0x95560, "get_property": 0x29D98,
        "role_lookup": 0x2995C, "ready": 0x954A8, "error": 0x95438,
    }),
}
# Hook-relative sites of the vol.fs_role read in the recompiled fstab.
ROLE_ADRP = -36  # adrp x1 + add x1 -> "vol.fs_role"
ROLE_CALL = -24  # bl get_property
ROLE_ERR = -20   # cbnz w0 -> error
READY_BR = 0x64  # b ready, end of the snprintf fs_spec path


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _kernel(source):
    return Kernel(source) if isinstance(source, (str, Path)) else source


def _word(kernel, address):
    return struct.unpack("<I", kernel.read(address, 4))[0]


def _signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def _pc(opcode, address, target, bits=26, shift=0):
    delta = target - address
    if delta % 4 or not -(1 << (bits - 1)) <= delta // 4 < (1 << (bits - 1)):
        raise ValueError(f"branch out of range/alignment: {address:#x} -> {target:#x}")
    return opcode | ((delta // 4 & ((1 << bits) - 1)) << shift)


def _target(word, address, bits=26, shift=0):
    return address + 4 * _signed((word >> shift) & ((1 << bits) - 1), bits)


@dataclass(frozen=True)
class Layout:
    profile: str
    base: int
    build: str = "20M73"

    def va(self, name):
        return self.base + BUILDS[self.build][2][name]

    @property
    def original_hook(self):
        return struct.pack("<II", 0xAA1703E0,  # mov x0, x23 (container)
                           _pc(0x94000000, self.va("hook") + 4, self.va("role_lookup")))


def _layout(kernel, build):
    base, size, _ = BUILDS[build]
    version = kernel.kexts.get(APFS, {}).get("CFBundleVersion")
    if version != VERSION:
        raise ValueError(f"需要 {build} APFS {VERSION}，当前为 {version}")
    text = next((s for s in kernel.ksegments(APFS) if s["name"] == "__TEXT_EXEC"), None)
    if text is None or text["vm"] != base:
        raise ValueError(f"unsupported {build} APFS executable layout")
    if text["fs"] != size or not text["prot"] & 4:
        raise ValueError("APFS executable size/protection mismatch")
    return Layout(PROFILES[base][0], base, build)


def _guards(kernel, layout, *, patched_data=None):
    checks = []
    for name, size in REGION_SIZES.items():
        address = layout.va(name)
        off = kernel.offset(address, size)
        data = bytearray((kernel.data if patched_data is None else patched_data)[off:off + size])
        if name == "fstab" and patched_data is not None:
            # The only allowed change in these guards is the four-byte hook.
            hook = layout.va("hook") - address
            data[hook:hook + 4] = layout.original_hook[:4]
        digest = _sha(data)
        if digest != PROFILES[layout.base][1][name]:
            raise ValueError(f"{layout.build} {name} before/after signature mismatch at {address:#x}")
        checks.append({"name": name, "va": hex(address), "end_va": hex(address + size),
                       "file_offset": off, "size": size, "sha256": digest})
    return checks


def verify_before(source, *, build="20M73"):
    """Fail closed on a different version, ABI, edited function or repeated apply."""
    kernel = _kernel(source)
    layout = _layout(kernel, build)
    hook = layout.va("hook")
    if kernel.read(hook, 8) != layout.original_hook:
        raise ValueError(f"{build} role hook mismatch/already patched at {hook:#x}")
    _guards(kernel, layout)
    # Independently check the relocated property name and both control-flow exits.
    adrp_at, add = struct.unpack("<II", kernel.read(hook + ROLE_ADRP, 8))
    if adrp_at & 0x9F00001F != 0x90000001 or add & 0xFFC003FF != 0x91000021:
        raise ValueError("vol.fs_role ADRP/ADD ABI mismatch")
    imm = ((adrp_at >> 29) & 3) | (((adrp_at >> 5) & 0x7FFFF) << 2)
    name = ((hook + ROLE_ADRP) & ~0xFFF) + (_signed(imm, 21) << 12) + ((add >> 10) & 0xFFF)
    if kernel.read(name, 12) != b"vol.fs_role\0":
        raise ValueError("relocated vol.fs_role property mismatch")
    call = hook + ROLE_CALL
    if _target(_word(kernel, call), call) != layout.va("get_property"):
        raise ValueError("get_property call mismatch")
    if _target(_word(kernel, hook + ROLE_ERR), hook + ROLE_ERR, 19, 5) != layout.va("error"):
        raise ValueError("fstab error exit mismatch")
    if _target(_word(kernel, hook + READY_BR), hook + READY_BR) != layout.va("ready"):
        raise ValueError("fstab ready exit mismatch")
    return layout


def _cave_bounds(kernel):
    host = next((s for s in kernel.segs if s["name"] == "__TEXT_EXEC"), None)
    if host is None or not host["prot"] & 4 or not host["sections"]:
        raise ValueError("no executable kernel padding host")
    return max(s["addr"] + s["size"] for s in host["sections"]), host["vm"] + host["fs"]


def _check_cave(kernel, address, claims=None, slides=None):
    start, end = _cave_bounds(kernel)
    if address % 16 or not start <= address or address + CAVE_SIZE > end:
        raise ValueError("cave is not aligned, file-backed executable padding")
    if kernel.read(address, CAVE_SIZE) != bytes(CAVE_SIZE):
        raise ValueError("cave before bytes are not all zero")
    for lo, hi, owner in kernel.claims() if claims is None else claims:
        if address < hi and lo < address + CAVE_SIZE:
            raise ValueError(f"cave overlaps {owner}")
    for slot in kernel.slide_slots() if slides is None else slides:
        if address < slot + 8 and slot < address + CAVE_SIZE:
            raise ValueError("cave overlaps a KASLR relocation slot")


def allocate_hook(kernel):
    """Use only unclaimed zero padding after the kernel's executable sections."""
    start, end = _cave_bounds(kernel)
    claims, slides = kernel.claims(), kernel.slide_slots()
    for gap in re.finditer(rb"\0{%d,}" % CAVE_SIZE, kernel.read(start, end - start)):
        address = (start + gap.start() + 15) & ~15
        while address + CAVE_SIZE <= start + gap.end():
            try:
                _check_cave(kernel, address, claims, slides)
                return address
            except ValueError:
                address += 16
    raise ValueError("内核执行段没有可用的 fstab 补丁空间")


def hook_code(address, layout):
    # Entered by B at the role call: x23 container, x1 role (u16), x25 DT node,
    # x28 fs_spec entry (fs_spec at +0, cap 0x20). The snprintf path ends at
    # ready with x25 == 0 (no owned object), like the default-spec path does.
    words = [
        0x7100043F,  # cmp w1, #1 (System)
        _pc(0x54000000, address + 4, address + 24, 19, 5),
        0x7101003F,  # cmp w1, #0x40 (Data)
        _pc(0x54000000, address + 12, address + 24, 19, 5),
        0xAA1703E0,  # mov x0, x23: original container for all other roles
        _pc(0x14000000, address + 20, layout.va("hook") + 4),
        0xAA1903E0,  # mov x0, x25: DT node (same as the vol.fs_role read)
        0x10000101,  # adr x1, .+32: PROPERTY at cave+60
        0xAA1C03E2,  # mov x2, x28: fs_spec entry, NOT iOS 15's x25
        0x52800403,  # mov w3, #32
        _pc(0x94000000, address + 40, layout.va("get_property")),
        _pc(0x35000000, address + 44, address + 56, 19, 5),
        0xD2800019,  # mov x25, #0: ready releases x25 if nonzero!
        _pc(0x14000000, address + 52, layout.va("ready")),
        _pc(0x14000000, address + 56, layout.va("error")),
    ]
    return struct.pack("<15I", *words) + PROPERTY


def _range(kernel, name, address, after):
    before = kernel.read(address, len(after))
    return {"name": name, "va": hex(address), "end_va": hex(address + len(after)),
            "file_offset": kernel.offset(address, len(after)), "size": len(after),
            "before": before.hex(), "after": after.hex()}


def _cave_report(kernel, cave):
    return {"va": hex(cave), "end_va": hex(cave + CAVE_SIZE),
            "file_offset": kernel.offset(cave), "size": CAVE_SIZE,
            "host": "__TEXT_EXEC padding", "alignment": 16,
            "before_all_zero": True, "unclaimed": True, "kaslr_slots": 0}


def verify_after(source, data, report, *, build="20M73"):
    """Verify guard windows, exact modifications and every byte outside them.

    Re-run this against the on-disk output or before combining a subsequent KPF.
    It intentionally rejects any change outside this patch's hook/cave.
    """
    kernel = _kernel(source)
    layout = verify_before(kernel, build=build)
    if report["profile"] != layout.profile or report["build"] != build:
        raise ValueError("volume profile mismatch")
    cave = int(report["cave"], 16)
    _check_cave(kernel, cave)
    if any(report[name] != hex(layout.va(name)) for name in OFFSETS):
        raise ValueError("reported hook/helper/exit VA mismatch")
    if (report["role_call"] != hex(layout.va("hook") + 4)
            or report["cave_range"] != _cave_report(kernel, cave)
            or report["guard_ranges"] != _guards(kernel, layout)
            or report["code_size"] != len(hook_code(cave, layout))
            or report["cave_size"] != CAVE_SIZE):
        raise ValueError("reported cave/guard range metadata mismatch")
    code = hook_code(cave, layout).ljust(CAVE_SIZE, b"\0")
    branch = struct.pack("<I", _pc(0x14000000, layout.va("hook"), cave))
    expected = [_range(kernel, "hook", layout.va("hook"), branch),
                _range(kernel, "cave", cave, code)]
    if report["modified_ranges"] != expected:
        raise ValueError("reported modification ranges/before/after bytes mismatch")
    if len(data) != len(kernel.data):
        raise ValueError("output KC size changed")
    cursor = 0
    for entry in sorted(expected, key=lambda r: r["file_offset"]):
        off, size = entry["file_offset"], entry["size"]
        if data[cursor:off] != kernel.data[cursor:off]:
            raise ValueError("output modified bytes outside hook/cave")
        if data[off:off + size] != bytes.fromhex(entry["after"]):
            raise ValueError(f"{entry['name']} after bytes mismatch")
        cursor = off + size
    if data[cursor:] != kernel.data[cursor:]:
        raise ValueError("output modified bytes outside hook/cave")
    _guards(kernel, layout, patched_data=data)
    if report["input_sha256"] != _sha(kernel.data) or report["output_sha256"] != _sha(data):
        raise ValueError("input/output report hash mismatch")
    return True


def apply(source, *, build="20M73"):
    """Apply in memory; never edits the input, runs KPF or contacts a device."""
    kernel = _kernel(source)
    layout = verify_before(kernel, build=build)
    cave = allocate_hook(kernel)
    code = hook_code(cave, layout)
    changes = [_range(kernel, "hook", layout.va("hook"),
                      struct.pack("<I", _pc(0x14000000, layout.va("hook"), cave))),
               _range(kernel, "cave", cave, code.ljust(CAVE_SIZE, b"\0"))]
    data = bytearray(kernel.data)
    for entry in changes:
        off = entry["file_offset"]
        data[off:off + entry["size"]] = bytes.fromhex(entry["after"])
    report = {
        "schema_version": 1, "patch": "kc.boot_volumes", "build": build,
        "apfs_version": VERSION, "profile": layout.profile,
        "source_kernel": str(kernel.path.resolve()),
        "input_sha256": _sha(kernel.data), "output_sha256": _sha(data),
        "input_size": len(kernel.data), "output_size": len(data),
        **{name: hex(layout.va(name)) for name in OFFSETS},
        "role_call": hex(layout.va("hook") + 4),
        "cave": hex(cave), "code_size": len(code), "cave_size": CAVE_SIZE,
        "cave_range": _cave_report(kernel, cave),
        "property": "vol.fs_spec", "buffer_size": 32,
        "abi": {"container": "x23", "dt_entry": "x25", "fs_spec": "x28",
                "ready_requires": "x25=0 (skip OSObject release)"},
        "roles": {"System": 1, "Data": 64, "others": "original lookup"},
        "missing_property": "original fstab error exit; no role fallback for System/Data",
        "modified_ranges": changes, "guard_ranges": _guards(kernel, layout),
        "kpf": {"required": False, "executed": False,
                "policy": "snapshot/SSV/livefs/remount/fakefs untouched"},
        "verification": {"before": True, "after": False, "outside_ranges_unchanged": False},
    }
    verify_after(kernel, data, report, build=build)
    report["verification"].update(after=True, outside_ranges_unchanged=True)
    return data, report


# Same transform interface as the iOS 14 implementation, but no DT side effects.
patch_kernel = apply


def build(source, out):
    """Write kc.boot_volumes.raw + boot-volumes.json in an offline output dir."""
    kernel = _kernel(source)
    out = Path(out)
    output = out / "kc.boot_volumes.raw"
    if output.resolve() == kernel.path.resolve():
        raise ValueError("refusing to overwrite input KC")
    data, report = apply(kernel)
    out.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    verify_after(kernel, output.read_bytes(), report)
    report["output_kernel"] = str(output.resolve())
    report["verification"]["disk_readback"] = True
    (out / "boot-volumes.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    report = build(args.kernel, args.out)
    print(f"{report['profile']}: {report['hook']} -> {report['cave']} -> {report['output_kernel']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
