"""沙盒按 macOS 的分工：exec 不套 seatbelt-profiles；SET_PROFILE/按名字的配置接受不生效；不向 containermanagerd 上行。"""
import struct

from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

NAMED = ((1, 0x10), (22, 0x7fc))                                  # (call, 原表项)：按名字应用、问内置配置


class SandboxMacos(KernelStep):
    id = "kc.sandbox_macos"
    feature = "macos"
    note = "沙盒按 macOS 分工：exec 不套 seatbelt-profiles；SET_PROFILE/按名字的配置接受不生效"

    def edit(self, ctx, ed):
        cfg = _sites.load(ctx, "SANDBOX_MACOS")
        amfi_site, amfi_none = cfg["amfi_site"], cfg["amfi_none"]
        dispatch, exit_va = cfg["dispatch"], cfg["exit"]
        table, table_base = cfg["table"], cfg["table_base"]
        upcall, resolved = cfg["upcall"], cfg["resolved"]

        kernel, data = ed.kernel, ed.data
        cave = allocate_prelink(kernel, 12, near=dispatch, reach=(1 << 20) - 0x4000)  # b.hi/cbnz 只能跳 ±1MB
        stub = [
            isa.cbz(cave, exit_va, 1, x=False, nonzero=True),      # cbnz w1, EXIT
            0x52800017,                                            # mov w23, #0
            isa.b(cave + 8, exit_va),                              # b EXIT
        ]
        sites = (
            (amfi_site, 0xB4000440, isa.b(amfi_site, amfi_none)),
            (dispatch, isa.b_cond(dispatch, exit_va, 8), isa.b_cond(dispatch, cave, 8)),   # b.hi
            (upcall, 0x394283E8, isa.b(upcall, resolved)),         # ldrb w8, [sp, #0xa0] → b
        )
        for va, old, new in sites:
            ed.write(va, old, new)
        for call, old in NAMED:                                    # 表项指到 cave+4：mov w23, #0; b EXIT
            ed.write(table + 4 * (call - 1), old, cave + 4 - table_base)
        off = kernel.offset(cave, 12)
        data[off:off + 12] = struct.pack("<3I", *stub)
