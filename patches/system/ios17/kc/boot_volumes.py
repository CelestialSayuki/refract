"""APFS 2236.140.6 按设备树的显式路径选 System/Data 卷，做法同 shared/kc/boot_volumes.py。

17 里角色一读出来就盖掉了设备树节点寄存器 x25，所以挂钩点在读角色的那条 ldrh 上，System/Data 分支自己补存角色。
"""
import hashlib
import struct

from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_hook
from patches.lib.kernel.step import KernelStep
from patches.shared.kc.boot_volumes import APFS, PROPERTY, SYSTEM_ROLE, container_code

APFS_VERSION = "2236.140.6"
HOOK, ORIGINAL = 0xfffffff006b6ba10, 0x7940aff9          # ldrh w25, [sp, #0x56]
GET_PROPERTY, READY, ERROR = 0xfffffff006b0b840, 0xfffffff006b6b968, 0xfffffff006b6b8fc
REGIONS = ((0xfffffff006b6b858, 0x400, "2dfb1ff3c78b43c42bfc3ded080ae34ca4fbf629eecdcb54bce2ac1d92efe08d"),
           (0xfffffff006b0b840, 0x100, "436b7c9d8e040ea0241138675a9b5d0e129cc730e0347af22a4ecb535cf41c3a"))
CAVE_SIZE = 128
ROLE_LOOKUP, CONTAINERS = 0xfffffff006b0b3b0, (0xfffffff006b6b6e0, 0xfffffff006b6b740)


def hook_code(at):
    size = 4 * 19
    fail = at + size - 4
    words = [
        0x7940afe1,                                  # ldrh w1, [sp, #0x56]
        0x7100043f, isa.b_cond(at + 8, at + 28, 0),  # System
        0x7101003f, isa.b_cond(at + 16, at + 28, 0),  # Data
        ORIGINAL, isa.b(at + 24, HOOK + 4),
        0x52801d88,                                  # mov w8, #0xec
        0x9b085b48,                                  # madd x8, x26, x8, x22
        0xb900e901,                                  # str w1, [x8, #0xe8]
        0xaa1903e0,                                  # mov x0, x25（节点）
        isa.adr(at + 44, at + size, 1),
        0xaa1c03e2,                                  # mov x2, x28（fs_spec 缓冲区）
        0x52800403,                                  # mov w3, #0x20
        isa.bl(at + 56, GET_PROPERTY),
        isa.cbz(at + 60, fail, 0, x=False, nonzero=True),
        0xd2800019,                                  # mov x25, #0（ready 会释放它）
        isa.b(at + 68, READY),
        isa.b(fail, ERROR),
    ]
    return struct.pack(f"<{len(words)}I", *words) + PROPERTY


class BootVolumes(KernelStep):
    id = "kc.boot_volumes"
    after = ("kc.legacy_sep",)
    note = "System / Data 按设备树的显式路径选卷"

    def edit(self, ctx, ed):
        version = ed.kernel.kexts[APFS]["CFBundleVersion"]
        if version != APFS_VERSION:
            raise ValueError(f"需要 APFS {APFS_VERSION}，当前为 {version}")
        for address, size, digest in REGIONS:
            if hashlib.sha256(ed.kernel.read(address, size)).hexdigest() != digest:
                raise ValueError(f"APFS 代码 {address:#x} 与预期不符")
        cave = allocate_hook(ed.kernel, CAVE_SIZE)
        code = hook_code(cave)
        find = cave + len(code)
        ed.place(cave, code + container_code(find, ROLE_LOOKUP))
        for site in CONTAINERS:
            ed.write(site - 4, struct.pack("<2I", SYSTEM_ROLE, isa.bl(site, ROLE_LOOKUP)), struct.pack("<2I", SYSTEM_ROLE, isa.bl(site, find)))
        ed.write(HOOK, ORIGINAL, isa.b(HOOK, cave))
