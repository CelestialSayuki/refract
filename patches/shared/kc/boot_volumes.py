"""APFS fstab：System/Data 用 DeviceTree 里显式写的 vol.fs_spec（14/15/16 共用，与 KPF 无关）。

原代码按 vol.fs_role 查卷（role_lookup）。hook 落在查卷前的那条 mov 上：System(1)/Data(0x40) 改为直接
读 vol.fs_spec 到 fs_spec 缓冲区再走原来的出口，其余 role 照旧。
"""
from dataclasses import dataclass
import hashlib
import struct

from patches.lib.kernel.cave import allocate_hook
from patches.lib.kernel.image import Kernel, write_output
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa

APFS = "com.apple.filesystems.apfs"
PROPERTY = b"vol.fs_spec\0"
CAVE_SIZE = 80


@dataclass(frozen=True)
class Layout:
    version: str            # APFS kext 版本
    hook: int               # mov x0, <容器>；下一条是 bl role_lookup
    container: int          # hook 处的原指令
    role_lookup: int
    get_property: int
    ready: int
    error: int
    entry: int              # 取 DeviceTree 节点到 x0 的指令
    buffer: int             # 取 fs_spec 缓冲区（0x20 字节）到 x2 的指令
    release: tuple = ()     # ready 会释放的寄存器先清零
    regions: tuple = ()     # (地址, 大小, sha256)


LAYOUTS = {
    "ios14": Layout("1677.142.1", 0xfffffff006888af8, 0xaa1803e0,           # x24
                    role_lookup=0xfffffff0068384fc, get_property=0xfffffff0068387bc,
                    ready=0xfffffff006888b48, error=0xfffffff006888c40,
                    entry=0xaa1a03e0, buffer=0xf9401fe2),                    # x26；[sp, #0x38]
    "ios15": Layout("1934.142.1", 0xfffffff0067b234c, 0xaa1703e0,           # x23
                    role_lookup=0xfffffff00674dad4, get_property=0xfffffff00674de9c,
                    ready=0xfffffff0067b2424, error=0xfffffff0067b24e0,
                    entry=0xaa1b03e0, buffer=0xaa1903e2, release=(0xd280001a,),   # x27；x25；x26
                    regions=((0xfffffff0067b1e6c, 0x71c, "698bb49a7ad453c4ebac7bce1084daa1d70c89da870ae75aa25cc8a8ebc81d4c"),
                             (0xfffffff00674de9c, 0x100, "98e7c35e29b85d92336565e31f110816c8c37242613a09c7b1c3cc4bf0a0bf29"),
                             (0xfffffff00674dad4, 0x60, "364aa246bdda826ba609f27ef2833e4d44976797649eee18fe77e2a3828c09e2"))),
    "ios16": Layout("2142.140.9", 0xfffffff006bbcec4, 0xaa1703e0,           # x23
                    role_lookup=0xfffffff006b57270, get_property=0xfffffff006b576ac,
                    ready=0xfffffff006bbce0c, error=0xfffffff006bbcd9c,
                    entry=0xaa1903e0, buffer=0xaa1c03e2, release=(0xd2800019,),   # x25；x28；x25
                    regions=((0xfffffff006bbc978, 0x6fc, "289cd11da22c51ae2588f4875f4dc722888bccc3a8aae5b26bee9ce33449c63f"),
                             (0xfffffff006b576ac, 0x100, "00226625befccbc3d91c2ab50720fc7ff509a8c2dced19e0cca625492d2c7b60"),
                             (0xfffffff006b57270, 0x60, "a52cc542690acec4857973dc6c7d751c8ce5dc61b5b403826df2f53f3bf0c3c2"))),
}


def hook_code(at, layout):
    size = 4 * (14 + len(layout.release))
    fail = at + size - 4
    words = [
        0x7100043f,                                     # cmp w1, #1（System）
        isa.b_cond(at + 4, at + 24, 0),
        0x7101003f,                                     # cmp w1, #0x40（Data）
        isa.b_cond(at + 12, at + 24, 0),
        layout.container,
        isa.b(at + 20, layout.hook + 4),
        layout.entry,
        isa.adr(at + 28, at + size, 1),                 # PROPERTY
        layout.buffer,
        0x52800403,                                     # mov w3, #0x20
        isa.bl(at + 40, layout.get_property),
        isa.cbz(at + 44, fail, 0, x=False, nonzero=True),
        *layout.release,
        isa.b(fail - 4, layout.ready),
        isa.b(fail, layout.error),
    ]
    return struct.pack(f"<{len(words)}I", *words) + PROPERTY


def adapt(kernel, name):
    """返回 (新内核字节, 报告)。"""
    layout = LAYOUTS[name]
    version = kernel.kexts[APFS]["CFBundleVersion"]
    if version != layout.version:
        raise ValueError(f"需要 APFS {layout.version}，当前为 {version}")
    if kernel.read(layout.hook, 8) != struct.pack("<II", layout.container,
                                                  isa.bl(layout.hook + 4, layout.role_lookup)):
        raise ValueError(f"{name} fstab 查卷处的原指令不符")
    for address, size, digest in layout.regions:
        if hashlib.sha256(kernel.read(address, size)).hexdigest() != digest:
            raise ValueError(f"{name} APFS 代码 {address:#x} 与预期不符")
    cave = allocate_hook(kernel, CAVE_SIZE)
    code = hook_code(cave, layout)
    data = bytearray(kernel.data)
    at = kernel.offset(cave, len(code))
    data[at:at + len(code)] = code
    struct.pack_into("<I", data, kernel.offset(layout.hook, 4), isa.b(layout.hook, cave))
    return data, dict(hook=hex(layout.hook), cave=dict(address=hex(cave), size=CAVE_SIZE))


class BootVolumes(KernelStep):
    id = "kc.boot_volumes"
    versions = tuple(LAYOUTS)
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy")
    note = "System / Data 按设备树的显式路径选卷"

    def build(self, ctx, source, work):
        data, report = adapt(Kernel(source), ctx.t["version"])
        return report | dict(output_kernel=write_output(work, "kc.boot_volumes.raw", data))
