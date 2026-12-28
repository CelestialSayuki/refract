"""APFS fstab：System/Data 用 DeviceTree 里显式写的 vol.fs_spec（与 KPF 无关）。

原代码按 vol.fs_role 查卷（role_lookup）。hook 落在查卷前的那条 mov 上：System(1)/Data(0x40) 改为直接
读 vol.fs_spec 到 fs_spec 缓冲区再走原来的出口，其余 role 照旧。各系统的地址写在 system/<系统>/kc/boot_volumes.py。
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


def adapt(kernel, layout):
    """返回 (新内核字节, 报告)。"""
    version = kernel.kexts[APFS]["CFBundleVersion"]
    if version != layout.version:
        raise ValueError(f"需要 APFS {layout.version}，当前为 {version}")
    if kernel.read(layout.hook, 8) != struct.pack("<II", layout.container,
                                                  isa.bl(layout.hook + 4, layout.role_lookup)):
        raise ValueError(f"APFS {version} fstab 查卷处的原指令不符")
    for address, size, digest in layout.regions:
        if hashlib.sha256(kernel.read(address, size)).hexdigest() != digest:
            raise ValueError(f"APFS {version} 代码 {address:#x} 与预期不符")
    cave = allocate_hook(kernel, CAVE_SIZE)
    code = hook_code(cave, layout)
    data = bytearray(kernel.data)
    at = kernel.offset(cave, len(code))
    data[at:at + len(code)] = code
    struct.pack_into("<I", data, kernel.offset(layout.hook, 4), isa.b(layout.hook, cave))
    return data, dict(hook=hex(layout.hook), cave=dict(address=hex(cave), size=CAVE_SIZE))


class BootVolumes(KernelStep):
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy")
    note = "System / Data 按设备树的显式路径选卷"
    layout = None            # Layout，各系统填

    def build(self, ctx, source, work):
        data, report = adapt(Kernel(source), self.layout)
        return report | dict(output_kernel=write_output(work, "kc.boot_volumes.raw", data))
