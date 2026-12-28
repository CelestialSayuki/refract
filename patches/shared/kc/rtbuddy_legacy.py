"""让新系统的 RTBuddy 说原机 ANS 固件的旧协议（0xA 握手、旧端点表；14/15/16 共用）。

HELLO 版本改成 10；端点表与端点分派换成 rtbuddy_legacy.S；aux/analytics 端点改到 31/32，用户端点从 6 起。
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


LAYOUTS = {
    "ios14": Layout(
        dict(STATE=0xd4, MAP_READY=0x101, PENDING_POWER=0x104, ENDPOINT="w20", BUILTINS=8),
        calls=dict(_alloc_endpoints=0xfffffff005e30754, _start_endpoint=0xfffffff005e30b9c,
                   _enabled_map_low=0xfffffff005e39214, _enabled_map_high=0xfffffff005e39214,
                   _set_state=0xfffffff005e316ec, _power_change=0xfffffff005e38bc8, _bad_map=0xfffffff005e408fc),
        jumps=dict(_dispatch_resume=0xfffffff005e30bd4, _dispatch_aux=0xfffffff005e30c80,
                   _dispatch_analytics=0xfffffff005e30d54, _dispatch_generic=0xfffffff005e30c30),
        sites=((0xfffffff005e38e9c, 0x71002d1f, 0x7100291f),        # HELLO 最低版本
               (0xfffffff005e38ea8, 0x71002d1f, 0x7100291f),        # HELLO 最高版本
               (0xfffffff005e38ed0, 0xd2800169, 0xd2800069),        # HELLO 应答
               (0xfffffff005e38ed4, 0xf2a00169, 0xf2a00149),
               (0xfffffff005e408d4, 0x5280016a, 0x5280014a),        # 报错里的版本
               (0xfffffff005e38f2c, 0xd10143ff, "_legacy_map"),
               (0xfffffff005e30bd0, 0x7100203f, "_legacy_endpoint_dispatch"),
               (0xfffffff005e30cc8, 0x528000c1, 0x528003e1),        # aux 端点 31
               (0xfffffff005e29f78, 0x528000e4, 0x52800404),        # analytics 端点 32
               (0xfffffff005e29fd8, 0x528000e4, 0x52800404),
               (0xfffffff005e33798, 0x51007c33, 0x51001433))),      # 用户端点从 6 起
    "ios15": Layout(
        dict(STATE=0x148, MAP_READY=0x101, PENDING_POWER=0x104, ENDPOINT="w22", BUILTINS=11, SET_STATE_SLOT=0x5c0),
        calls=dict(_alloc_endpoints=0xfffffff005c26ae8, _start_endpoint=0xfffffff005c27680,
                   _enabled_map_low=0xfffffff005c32bcc, _enabled_map_high=0xfffffff005c32bcc,
                   _power_change=0xfffffff005c32470, _bad_map=0xfffffff005c40580),
        jumps=dict(_dispatch_resume=0xfffffff005c276a0, _dispatch_aux=0xfffffff005c277e0,
                   _dispatch_analytics=0xfffffff005c27818, _dispatch_generic=0xfffffff005c277c4),
        sites=((0xfffffff005c32744, 0x7100311f, 0x7100291f),
               (0xfffffff005c32750, 0x7100311f, 0x7100291f),
               (0xfffffff005c32780, 0xd2800189, 0xd2800069),
               (0xfffffff005c32784, 0xf2a00189, 0xf2a00149),
               (0xfffffff005c3288c, 0x5280018a, 0x5280014a),
               (0xfffffff005c328bc, 0xd10143ff, "_legacy_map"),
               (0xfffffff005c2769c, 0x71002c3f, "_legacy_endpoint_dispatch"),
               (0xfffffff005c277ec, 0x528000c1, 0x528003e1),
               (0xfffffff005c243a0, 0x528000e4, 0x52800404),
               (0xfffffff005c2bb98, 0x51007c33, 0x51001433)),
        text=(0xfffffff005c18000, 0x29fb8, "04bf6d673e654ba307bdcbca06905f35116ff2887f93745aff7248c3e80e2803")),
    "ios16": Layout(
        dict(STATE=0x140, MAP_READY=0x109, PENDING_POWER=0x10c, ENDPOINT="w22", BUILTINS=11, SET_STATE_SLOT=0x5c0),
        calls=dict(_alloc_endpoints=0xfffffff0068ae5f8, _start_endpoint=0xfffffff0068af1e4,
                   _enabled_map_low=0xfffffff0068bae08, _enabled_map_high=0xfffffff0068bae08,
                   _power_change=0xfffffff0068ba6d0, _bad_map=0xfffffff0068c91f8),
        jumps=dict(_dispatch_resume=0xfffffff0068af204, _dispatch_aux=0xfffffff0068af34c,
                   _dispatch_analytics=0xfffffff0068af384, _dispatch_generic=0xfffffff0068af330),
        sites=((0xfffffff0068ba9ac, 0x7100313f, 0x7100293f),
               (0xfffffff0068ba9bc, 0x7100313f, 0x7100293f),
               (0xfffffff0068ba9e4, 0xd2800189, 0xd2800069),
               (0xfffffff0068ba9e8, 0xf2a00189, 0xf2a00149),
               (0xfffffff0068baad4, 0x5280018a, 0x5280014a),
               (0xfffffff0068baafc, 0xd10143ff, "_legacy_map"),
               (0xfffffff0068af200, 0x71002c3f, "_legacy_endpoint_dispatch"),
               (0xfffffff0068af358, 0x528000c1, 0x528003e1),
               (0xfffffff0068ab9b4, 0x528000e4, 0x52800404),
               (0xfffffff0068b3914, 0x51007c33, 0x51001433)),
        text=(0xfffffff00689f000, 0x2c214, "a0eb8ebc986f98edd6d7db6095ca0e85b173721681b7627f950f3bdec72897de")),
}


def adapt(kernel, name, work):
    """返回 (新内核字节, 报告)。"""
    layout = LAYOUTS[name]
    if layout.text:
        address, size, digest = layout.text
        if hashlib.sha256(kernel.read(address, size)).hexdigest() != digest:
            raise ValueError(f"{name} RTBuddy 代码与预期不符")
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
            raise ValueError(f"{name} RTBuddy 指令不匹配：{address:#x}")
        struct.pack_into("<I", data, at, isa.b(address, places[new]) if isinstance(new, str) else new)
    return data, dict(protocol=10, caves=[dict(address=hex(cave), size=len(code))])


class RtbuddyLegacy(KernelStep):
    id = "kc.rtbuddy_legacy"
    versions = tuple(LAYOUTS)
    after = ("kc.legacy_sep",)
    note = "原机 ANS 固件的旧协议：RTBuddy 0xA 握手、旧端点表"

    def build(self, ctx, source, work):
        Path(work).mkdir(parents=True, exist_ok=True)
        data, report = adapt(Kernel(source), ctx.t["version"], work)
        return report | dict(output_kernel=write_output(work, "kc.rtbuddy_legacy.raw", data))
