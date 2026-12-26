"""12.5.8 的 Wi-Fi 驱动定时上报三份统计，13 起 IO80211Family 改了它们的布局：缓冲区只有 0x520、0x220、0x164 字节，框架读到 0x770，
越过分配的内存就崩（J72 的 15 上机撞到，13、14 只是没撞上；13 的芯片统计没变）。在框架的入口按新布局另拼一份再交给它。

字段是按两边 IOReporter 的通道名逐个对出来的；旧驱动没有的留 0。15 去掉了 HSIC 唤醒那几项。
"""
import os
from pathlib import Path
import struct

from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes.kc import KC
from patches.lib.epitaxy.classes.transplant import HOSTS_BY_KIND, _alloc, _claims

_K = 0xfffffff000000000
# (旧偏移, 新偏移, 长度)
FRAMES = ((0, 0, 0x40), (0x40, 0xb0, 0x40), (0x80, 0x160, 0x70), (0xf0, 0x248, 0x70), (0x160, 0x330, 0xc0))         # 控制帧收、发，数据帧收、发，管理帧
_COUNTERS = ((0x220, 0x428, 0x68), (0x2a8, 0x4c0, 0x88), (0x330, 0x550, 0x38), (0x3d8, 0x608, 0x18), (0x368, 0x598, 0x70), (0x3f0, 0x628, 0x60))
COUNTERS = {13: (*_COUNTERS, (0x450, 0x688, 0x60), (0x4b0, 0x6e8, 0x70)), 15: (*_COUNTERS, (0x450, 0x690, 0x60), (0x4b0, 0x6f8, 0x70))}
_CHIP = ((0, 0, 0x34), (0x34, 0x38, 4), (0x38, 0x4c, 0x30))
CHIP = {14: (*_CHIP, (0x84, 0xfc, 0x10), (0x94, 0x10c, 0x5c), (0x68, 0xe0, 0x1c), (0x148, 0x1c0, 0x1c)),
        15: (*_CHIP, (0x84, 0xe0, 0x10), (0x94, 0xf0, 0x5c), (0x148, 0x14c, 0x1c))}
COUNTERS[14] = COUNTERS[13]
# (框架的入口, 它调的函数, 转换表)
REPORTS = {
    13: ((0x6472874, 0x64bbc0c, COUNTERS[13]), (0x64727d4, 0x64bc550, FRAMES)),
    14: ((0x6336b78, 0x63cc11c, COUNTERS[14]), (0x6336ad8, 0x63cd4b8, FRAMES), (0x6336ab4, 0x63c9a98, CHIP[14])),
    15: ((0x61e96a0, 0x62bae04, COUNTERS[15]), (0x61e95f0, 0x62bc464, FRAMES), (0x61e95bc, 0x62b8814, CHIP[15])),
}
# x0 = 控制器，x2 = 旧统计，x3 = 转换表，x4 = 真正的函数。取 [x0,#0x168]，空就返回 0；栈上清出 0x780 字节，按表搬，调 x4，返回 1
CONVERT = (0xa9bf7bfd, 0x910003fd, 0xf940b400, 0xb40002c0, 0xd11e03ff, 0x910003e5, 0x911e03e6, 0xa8817cbf, 0xeb0600bf, 0x54ffffc1, 0x78402465, 0x78402466, 0x78402467, 0x34000107,
           0x8b050045, 0x8b2663e6, 0x510010e7, 0xb86748a8, 0xb82748c8, 0x35ffffa7, 0x17fffff6, 0x910003e1, 0xd63f0080, 0x52800020, 0x910003bf, 0xa8c17bfd, 0xd65f03c0)


def install(source, version, output_dir):
    """source：还没搬驱动的内核。返回改好的内核路径。"""
    kc, reports = KC(source), REPORTS[version]
    for entry, target, _ in reports:
        words = struct.unpack("<9I", kc.k.read(_K + entry, 36))
        calls = [isa.branch_target(w, _K + entry + 4 * i) for i, w in enumerate(words) if w >> 26 == 0x25]
        if not any(w & 0xfffffc00 == 0xf940b400 for w in words) or calls[:1] != [_K + target]:       # ldr x?, [x?, #0x168]
            raise ValueError(f"{_K + entry:#x}: 不是预期的统计入口")
    tables = [b"".join(struct.pack("<3H", *row) for row in table) + bytes(6) for _, _, table in reports]
    size = 4 * len(CONVERT) + 20 * len(reports) + sum(map(len, tables))
    at = _alloc(kc, size, 16, HOSTS_BY_KIND["code"], _claims(kc))[0]
    code, stubs = struct.pack(f"<{len(CONVERT)}I", *CONVERT), []
    data_at = at + len(code) + 20 * len(reports)
    for (_, target, _), table in zip(reports, tables):
        here = at + len(code)
        stubs.append(here)
        code += isa.address(here, data_at, 3) + isa.address(here + 8, _K + target, 4) + struct.pack("<I", isa.b(here + 16, at))
        data_at += len(table)
    code += b"".join(tables)
    data = bytearray(kc.k.data)
    for a, raw in ((at, code), *((_K + entry, struct.pack("<I", isa.b(_K + entry, stub))) for (entry, _, _), stub in zip(reports, stubs))):
        o = kc.k.offset(a, len(raw))
        data[o:o + len(raw)] = raw
    out = Path(output_dir) / "kernel.stats.raw"
    os.makedirs(output_dir, exist_ok=True)
    out.write_bytes(data)
    return out
