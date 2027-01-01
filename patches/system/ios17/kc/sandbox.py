"""tvOS 17.6.1 的三份沙盒数据（平台 profile、内置 profile 集合、protobox 集合）整份换成 iPadOS 17.7.12 内核里的。

两份内核的初始化代码逐条同构，但 17.7.12 比 tvOS 17.6.1 多一个操作 process-info-sandbox-container，
process-info-rusage 的位置也变了。profile 按操作号排的表，内核又核对表长，所以三份数据都按操作名重排成
tvOS 的编号（iOS 多出的操作丢掉，归默认规则）。节点和字符串区全是相对偏移，原样搬。
换上 iOS 版后，16 那样单独关 protobox、放行缺 profile 的守护进程都不需要。17 的系统已经没有 oscard，
留下的 protobox 是照它自己那版录的名单，搬来的 15 版一写日志就被拒而崩溃，这一份改成不限制；
有基带时换进来的 16 版 CommCenter 和两个 helper 同理。全部按特征定位：
三个集合按初始化出错串和集合名找加载点。数据放进扩容后的 __PLK_TEXT_EXEC 零填充（只读取，不执行）。
"""
import re
import struct

import capstone
import numpy as np

from core import firmware
from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.lib.kernel.step import KernelStep

MD = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
IOS_KERNEL = "j71b-21H472/kernel.raw"
OLDER = (b"/usr/libexec/oscard",)           # 搬来的是旧版程序，protobox 里的名单对不上
BASEBAND = tuple(b"/System/Library/Frameworks/CoreTelephony.framework/Support/" + name
                 for name in (b"CommCenter", b"CommCenterRootHelper", b"CommCenterMobileHelper"))      # 有基带时这三个换成 16 的
PLATFORM_ERROR = "failed to initialize platform sandbox"


def _string_ref(kernel, text, exact):
    """引用某字符串（exact：整串相等；否则按子串找串首）的唯一一处 adrp+add 地址。"""
    at = kernel.data.find(b"\0" + text.encode() + b"\0") + 1 if exact else \
        kernel.data.rfind(b"\0", 0, kernel.data.find(text.encode())) + 1
    seg = next(s for s in kernel.segs if s["fo"] <= at < s["fo"] + s["fs"])
    target = seg["vm"] + at - seg["fo"]
    hits = []
    for s in kernel.segs:
        if s["name"] not in ("__TEXT_EXEC", "__PLK_TEXT_EXEC") or not s["fs"]:
            continue
        words = np.frombuffer(kernel.read(s["vm"], s["fs"] & ~3), "<u4")
        index, pages = isa.adrps(words, s["vm"])
        for j in np.nonzero(pages == target & ~0xfff)[0]:
            i = int(index[j])
            if isa.address_target(int(words[i]), int(words[i + 1]), s["vm"] + 4 * i) == target:
                hits.append(s["vm"] + 4 * i)
    if len(hits) != 1:
        raise ValueError(f"{text!r} 的引用应唯一，找到 {len(hits)} 处")
    return hits[0]


def _window(kernel, start, count):
    return list(MD.disasm(kernel.read(start, 4 * count), start))


def _pair(kernel, pc):
    return isa.address_target(*struct.unpack("<II", kernel.read(pc, 8)), pc)


def _size_at(kernel, pc, reg):
    """movz wN, #lo ; movk wN, #hi, lsl #16"""
    lo, hi = struct.unpack("<II", kernel.read(pc, 8))
    if lo & 0xffe0001f != 0x52800000 | reg or hi & 0xffe0001f != 0x72a00000 | reg:
        raise ValueError(f"{pc:#x} 不是装 w{reg} 长度的 movz/movk")
    return (lo >> 5 & 0xffff) | (hi >> 5 & 0xffff) << 16


def _collection(kernel, name):
    """集合加载点：adrp x1,名字 之后是 adrp/add x2（数据）… movz/movk w3（长度）、bl。"""
    at = _string_ref(kernel, name, exact=True)
    code = _window(kernel, at, 10)
    data = next(i.address for i in code if i.mnemonic == "adrp" and i.op_str.startswith("x2,"))
    size = next(i.address for i in code if i.mnemonic == "mov" and i.op_str.startswith("w3,"))
    return dict(data_pc=data, size_pc=size, address=_pair(kernel, data), size=_size_at(kernel, size, 3))


def _platform(kernel):
    """平台 profile：初始化出错分支之前最近的 adrp/add x8 ; movz/movk w9 ; stp x8, x9, [x0]，及其后的参数。"""
    error = _string_ref(kernel, PLATFORM_ERROR, exact=False)
    words = struct.unpack("<600I", kernel.read(error - 2400, 2400))
    # 出错分支在函数尾部，往前找 stp x8, x9, [x0]
    hits = [error - 2400 + 4 * i for i, w in enumerate(words) if w == 0xa9002408]
    if not hits:                       # 错误分支离得远（tvOS 把它排在函数末尾）
        words = struct.unpack("<1200I", kernel.read(error - 4800, 4800))
        hits = [error - 4800 + 4 * i for i, w in enumerate(words) if w == 0xa9002408]
    if len(hits) != 1:
        raise ValueError(f"平台 profile 装载点应唯一，找到 {len(hits)} 处")
    stp = hits[0]
    data_pc, size_pc = stp - 16, stp - 8
    code = _window(kernel, stp, 24)

    def one(mnemonic, prefix, start=0):
        return [i for i in code[start:] if i.mnemonic == mnemonic and i.op_str.startswith(prefix)]

    count = one("mov", "w8,")[0]
    vectors = one("ldr", "q0,")
    first = one("mov", "w1,")[0]
    second = next(i for i in _window(kernel, first.address + 4, 24) if i.mnemonic == "mov" and i.op_str.startswith("w1,"))
    constants = []
    for load in vectors[:2]:
        word = int.from_bytes(load.bytes, "little")
        adrp = struct.unpack("<I", kernel.read(load.address - 4, 4))[0]
        page = isa.address_target(adrp, 0x91000000 | (adrp & 31) << 5 | (adrp & 31), load.address - 4)
        constants.append(kernel.read(page + (word >> 10 & 0xfff) * 16, 16))
    return dict(data_pc=data_pc, size_pc=size_pc, address=_pair(kernel, data_pc), size=_size_at(kernel, size_pc, 9),
                count_pc=count.address, vector_pcs=[v.address for v in vectors[:2]], vectors=constants,
                w1_pcs=(first.address, second.address),
                values=[struct.unpack("<I", kernel.read(pc, 4))[0] for pc in (count.address, first.address, second.address)])


def operations(kernel):
    """Sandbox 的操作名表（按操作号）：default 起的一串字符串指针。"""
    start = kernel.data.find(b"\0appleevent-send\0") + 1
    seg = next(s for s in kernel.segs if s["fo"] <= start < s["fo"] + s["fs"])
    target = seg["vm"] + start - seg["fo"]
    words = np.frombuffer(kernel.data[:len(kernel.data) & ~7], "<u8")
    hits = np.nonzero(words == target)[0]
    if len(hits) != 1:
        raise ValueError(f"操作名表应唯一，找到 {len(hits)} 处")

    def name(value):
        try:
            at = kernel.offset(int(value))
        except Exception:
            return ""
        text = kernel.data[at:kernel.data.find(b"\0", at)].decode("ascii", "replace")
        return text if re.fullmatch(r"[a-z0-9*-]+", text) else ""

    index, names = int(hits[0]) - 1, []
    while name(words[index]):
        names.append(name(words[index]))
        index += 1
    if names[0] != "default":
        raise ValueError(f"操作名表开头不是 default：{names[:3]}")
    return names


def _order(ours, theirs, count, their_count):
    """新表第 i 项取 iOS 表的第几项。count 是 profile 里操作表的长度（操作名表末尾几个不进 profile）。"""
    index = {name: i for i, name in enumerate(theirs[:their_count])}
    missing = [name for name in ours[:count] if name not in index]
    if missing:
        raise ValueError(f"iOS profile 里没有这些操作：{missing}")
    return [index[name] for name in ours[:count]]


def convert_collection(blob, order, their_count, older=OLDER):
    """集合（类型 0x8000）：头 0xe 字节 + 正则/变量/状态/索引表 + profile 记录 + 节点 + 数据。"""
    kind, nodes, ops, nvars, states, _, profiles, regexes, extra = struct.unpack_from("<HHBBBBHHH", blob)
    if kind != 0x8000 or ops != their_count:
        raise ValueError(f"集合头不对：类型 {kind:#x}，操作数 {ops}")
    start = 0xe + 2 * (regexes + nvars + states + extra)
    record = 4 + 2 * their_count
    out = bytearray(blob[:start])
    out[4] = len(order)
    strings = (start + profiles * record + 7 & ~7) + 8 * nodes
    for n in range(profiles):
        entry = blob[start + n * record:start + (n + 1) * record]
        table = struct.unpack_from(f"<{their_count}H", entry, 4)
        at = strings + 8 * struct.unpack_from("<H", entry)[0]
        if blob[at + 2:at + 2 + struct.unpack_from("<H", blob, at)[0]].rstrip(b"\0") in older:
            table = table[:1] * their_count               # 全归 default（放行）
        out += entry[:4] + struct.pack(f"<{len(order)}H", *(table[i] for i in order))
    rest = blob[(start + profiles * record + 7) & ~7:]
    return bytes(out + bytes(-len(out) & 7) + rest)


def convert_platform(blob, order, their_count):
    """单个 profile：操作表紧跟在各张表后面。返回 (新数据, (操作表偏移, 节点区偏移, 数据区偏移))。"""
    kind, nodes, ops, nvars, states, _, profiles, regexes, extra = struct.unpack_from("<HHBBBBHHH", blob)
    if kind != 0 or ops != their_count or profiles:
        raise ValueError(f"平台 profile 头不对：类型 {kind:#x}，操作数 {ops}")
    start = 0xe + 2 * (regexes + nvars + states + extra)
    start += start & 1
    table = struct.unpack_from(f"<{their_count}H", blob, start)
    out = bytearray(blob[:start])
    out[4] = len(order)
    out += struct.pack(f"<{len(order)}H", *(table[i] for i in order))
    out += bytes(-len(out) & 7)
    node_base = len(out)
    out += blob[(start + 2 * their_count + 7) & ~7:]
    return bytes(out), (start, node_base, node_base + 8 * nodes)


def sites(kernel):
    return dict(builtin=_collection(kernel, "builtin collection"), protobox=_collection(kernel, "protobox collection"),
                platform=_platform(kernel))


def apply(ed, ios, older=OLDER):
    kernel = ed.kernel
    here, there = sites(kernel), sites(ios)

    def word(pc, value):
        ed.write(pc, kernel.read(pc, 4), value)

    ours, others = operations(kernel), operations(ios)
    count = kernel.read(here["platform"]["address"] + 4, 1)[0]
    their_count = ios.read(there["platform"]["address"] + 4, 1)[0]
    order = _order(ours, others, count, their_count)
    blobs = {name: ios.read(there[name]["address"], there[name]["size"]) for name in here}
    blobs["platform"], layout = convert_platform(blobs["platform"], order, their_count)
    for name in ("builtin", "protobox"):
        blobs[name] = convert_collection(blobs[name], order, their_count, older)
    if struct.unpack("<QQ", there["platform"]["vectors"][0])[0] != layout[0]:
        raise ValueError("平台 profile 的操作表偏移和 iOS 内核的参数对不上")
    constants = struct.pack("<4Q", layout[0], layout[1], layout[2], layout[0])

    # 一整块：三份数据各 16 字节对齐，后接两个 16 字节常量；末尾非零护栏，免得后续分配从结尾的 NUL 起占位
    offsets, size = {}, 0
    for name, blob in blobs.items():
        offsets[name] = size
        size = (size + len(blob) + 15) & ~15
    constants_at = size
    payload = bytearray(size) + constants + b"\xff" * 16
    for name, blob in blobs.items():
        payload[offsets[name]:offsets[name] + len(blob)] = blob
    base = allocate_prelink(kernel, len(payload))
    if base & 15:
        raise ValueError("分配地址没有 16 字节对齐")
    ed.place(base, payload)

    for name, site in here.items():
        pc, target = site["data_pc"], base + offsets[name]
        reg = struct.unpack("<I", kernel.read(pc, 4))[0] & 31
        ed.write(pc, kernel.read(pc, 8), isa.address(pc, target, reg))
        value = len(blobs[name])
        regw = 9 if name == "platform" else 3
        word(site["size_pc"], 0x52800000 | (value & 0xffff) << 5 | regw)
        word(site["size_pc"] + 4, 0x72a00000 | (value >> 16) << 5 | regw)
    platform, theirs = here["platform"], there["platform"]
    for pc, value in zip((platform["count_pc"], *platform["w1_pcs"]), theirs["values"]):
        word(pc, value)
    for i, pc in enumerate(platform["vector_pcs"]):
        target = base + constants_at + 16 * i
        word(pc - 4, isa.adrp(pc - 4, target, 8))
        word(pc, 0x3dc00100 | (target & 0xfff) // 16 << 10)     # ldr q0, [x8, #imm]
    return dict(blob=hex(base), size=len(payload), operations=[count, their_count],
                sizes={name: [here[name]["size"], len(blobs[name])] for name in here})


class Sandbox(KernelStep):
    id = "kc.sandbox"
    requires = ("kc.base", "kc.native_drivers")
    note = "平台 profile、内置与 protobox 集合换 iOS 17 版"

    def edit(self, ctx, ed):
        older = OLDER + (BASEBAND if "baseband" in ctx.t.get("features", ()) else ())
        return apply(ed, Kernel(firmware.get(IOS_KERNEL)), older)
