"""让新系统的 RTBuddy 说原机 ANS 固件的旧协议（0xA 握手、旧端点表）。

HELLO 版本改成 10；端点表与端点分派换成 rtbuddy_legacy.S；aux/analytics 端点改到 31/32，用户端点从 6 起。
各系统的地址写在 system/<系统>/kc/rtbuddy_legacy.py。
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import struct

from core.assembly import assemble
from patches.lib.kernel.cave import allocate_hook
from patches.lib.kernel.image import Kernel, write_output
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa

SOURCE = Path(__file__).with_suffix(".S")


@dataclass(frozen=True)
class Layout:
    defines: dict
    calls: dict                 # 汇编符号 → bl 目标
    jumps: dict                 # 汇编符号 → b 目标
    sites: tuple                # (地址, 原指令, 新指令或汇编入口)
    text: tuple = ()            # RTBuddy __TEXT_EXEC 的 (地址, 大小, sha256)


def adapt(kernel, layout, work):
    """返回 (新内核字节, 报告)。"""
    if layout.text:
        address, size, digest = layout.text
        if hashlib.sha256(kernel.read(address, size)).hexdigest() != digest:
            raise ValueError(f"RTBuddy 代码与预期不符")
    code, symbols = assemble(SOURCE, Path(work) / "rtbuddy-legacy.o", layout.defines)
    cave = allocate_hook(kernel, len(code))
    places = {n: cave + at for n, at in symbols.items()}
    for table, encode in ((layout.calls, isa.bl), (layout.jumps, isa.b)):
        for symbol, target in table.items():
            struct.pack_into("<I", code, symbols[symbol], encode(places[symbol], target))
    data = bytearray(kernel.data)
    at = kernel.offset(cave, len(code))
    data[at:at + len(code)] = code
    for address, expected, new in layout.sites:
        at = kernel.offset(address, 4)
        if struct.unpack_from("<I", data, at)[0] != expected:
            raise ValueError(f"RTBuddy 指令不匹配：{address:#x}")
        struct.pack_into("<I", data, at, isa.b(address, places[new]) if isinstance(new, str) else new)
    return data, dict(protocol=10, caves=[dict(address=hex(cave), size=len(code))])


class RtbuddyLegacy(KernelStep):
    after = ("kc.legacy_sep",)
    note = "原机 ANS 固件的旧协议：RTBuddy 0xA 握手、旧端点表"
    layout = None            # Layout，各系统填

    def build(self, ctx, source, work):
        Path(work).mkdir(parents=True, exist_ok=True)
        data, report = adapt(Kernel(source), self.layout, work)
        return report | dict(output_kernel=write_output(work, "kc.rtbuddy_legacy.raw", data))
