"""macOS 的 Wi-Fi 程序用 iOS 的 IO80211 驱动（J96 15.8.8 19H422 地址，平移自 T7001 -0x14000 / -0x4000）。"""
import struct

from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa

CHECK = 0xfffffff0061f7084
CHECK_HEAD = (0xD100C3FF, 0xA9014FF4)
ENT_TEXT = b"com.apple.wlan.authentication\0"
ENT_SCAN_WORDS = 32
FALLBACK = 0xfffffff0061f70dc
FALLBACK_WORDS = (0x9403221B, 0x7100001F, 0x1A9F17E8)
PROC_PID_GOT = 0xfffffff006e87778
SITES = (
    (0xfffffff0061ef310, 20, True, ((-0x2c, 0xF9400054),
                                    (4, 0x370000E0),
                                    (0x34, 0xEB08029F))),
    (0xfffffff00621d5ac, 20, False, ((-0x28, 0xAA0103F4),
                                     (4, 0x370000E0),
                                     (0x34, 0x6B08029F))),
    (0xfffffff006258658, 21, True, ((-0x20, 0x926CFAA8),
                                    (4, 0x37000160))),
)
SCAN_SITES = (
    (0xfffffff0062509e8, (0xD10343FF, 0xA9076FFC), (0x52800000, 0xD65F03C0)),
    (0xfffffff006252948, (0x52808888, 0x72BC1048, 0x321F0113),
     (0x52808888, 0x72BC1048, 0x528000B3)),
)
STUB_WORDS = 10


def _adrp_add_targets(word, pc0, count):
    words = [word(pc0 + 4 * i) for i in range(count)]
    found = []
    for i, w in enumerate(words):
        if w & 0x9F000000 != 0x90000000:
            continue
        rd = w & 31
        page = isa.adr_target(w, pc0 + 4 * i)
        for j in range(i + 1, min(i + 4, count)):
            v = words[j]
            if v & 0xFF800000 == 0x91000000 and (v >> 5) & 31 == rd and v & 31 == rd:
                found.append((page + ((v >> 10) & 0xFFF)) & 0xFFFFFFFFFFFFFFFF)
                break
    return found


def _stub(pc, reg, wide):
    body = []
    if wide:
        body += [0xD360FC10 | reg << 5, ("cbnz x16", None)]
    body += [0x12003C10 | reg << 5,
             0x528D3931,
             0x6B11021F,
             ("b.ne", None),
             ("tbz", reg),
             0x52800020,
             0xD65F03C0]
    tail = 4 * len(body)
    words = []
    for i, w in enumerate(body):
        if isinstance(w, tuple):
            kind, arg = w
            w = {"cbnz x16": isa.cbz(4 * i, tail, 16, nonzero=True), "b.ne": isa.b_cond(4 * i, tail, 1),
                 "tbz": isa.encode_pc(0x36F00000 | (arg or 0), 4 * i, tail, 14, 5)}[kind]
        words.append(w)
    words.append(isa.b(pc + tail, CHECK))
    return words


class Wlan(KernelStep):
    id = "kc.wlan"
    feature = "macos"
    note = "macOS 的 Wi-Fi 程序：读状态不要授权（写要 root 或授权），扫描不降级成只读缓存、结束码按 macOS 约定"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        word = lambda va: struct.unpack_from("<I", data, kernel.offset(va, 4))[0]
        if tuple(word(CHECK + 4 * i) for i in range(2)) != CHECK_HEAD:
            raise ValueError("IO80211 ioctl 权限检查函数变化")
        ents = []
        for va in _adrp_add_targets(word, CHECK, ENT_SCAN_WORDS):
            try:
                if kernel.read(va, len(ENT_TEXT)) == ENT_TEXT:
                    ents.append(va)
            except ValueError:
                pass
        if len(ents) != 1:
            raise ValueError(f"IO80211 ioctl 权限检查查的 entitlement 变化（找到 {len(ents)} 处）")
        if tuple(word(FALLBACK + 4 * i) for i in range(3)) != FALLBACK_WORDS:
            raise ValueError("IO80211 ioctl 权限检查的兜底判断变化")
        symbols = kernel.symbols()
        if struct.unpack_from("<Q", data, kernel.offset(PROC_PID_GOT, 8))[0] != symbols["_proc_pid"]:
            raise ValueError("IO80211 权限检查兜底调的不是 proc_pid")
        for site, reg, wide, context in SITES:
            if word(site) != isa.bl(site, CHECK):
                raise ValueError(f"IO80211 ioctl 调用点 {site:#x} 不是 bl 权限检查")
            for delta, old in context:
                if word(site + delta) != old:
                    raise ValueError(f"IO80211 ioctl 调用点 {site:#x}{delta:+#x} 指令变化")

        struct.pack_into("<I", data, kernel.offset(FALLBACK, 4), isa.bl(FALLBACK, symbols["_proc_suser"]))
        cave = allocate_prelink(kernel, 4 * STUB_WORDS * len(SITES), near=CHECK, reach=1 << 27)
        for n, (site, reg, wide, _) in enumerate(SITES):
            pc = cave + 4 * STUB_WORDS * n
            stub = _stub(pc, reg, wide)
            off = kernel.offset(pc, 4 * len(stub))
            data[off:off + 4 * len(stub)] = struct.pack(f"<{len(stub)}I", *stub)
            struct.pack_into("<I", data, kernel.offset(site, 4), isa.bl(site, pc))
        for site, old, new in SCAN_SITES:
            off = kernel.offset(site, 4 * len(old))
            if struct.unpack_from(f"<{len(old)}I", data, off) != old:
                raise ValueError(f"IO80211 扫描补丁位置 {site:#x} 变化")
            struct.pack_into(f"<{len(new)}I", data, off, *new)
