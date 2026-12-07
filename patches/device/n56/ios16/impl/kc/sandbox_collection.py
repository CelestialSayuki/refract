"""内置 profile 集合（"builtin collection"）换成 iPhone 8 Plus 16.7.16 内核里的那份。

tvOS 16.6 的集合缺 iPhone 守护进程的 profile（CommCenter、ptpd、healthd 等），sandbox_builtin 让它们以
"无 profile"运行；而 iOS 平台 profile 对这种进程拒绝 iokit-open-user-client（第 29/30 轮：
CommCenter RootDomainUserClient、ptpd IOUSBDeviceInterfaceUserClient "failed MACF"）。
换成 iOS 集合后这些进程拿到自己原生的 profile，和真机一致。

两边加载路径同源：collection 加载函数（tvOS 0xfffffff0065d45b4 / iOS 0xfffffff00650f678）与插入回调
（0xfffffff0065e047c / 0xfffffff00651c754）除 PC 相对字段外逐条相同，加载前注册的 0x151 项表逐项相同。
集合格式由头自描述，加载调用只有地址和大小两个参数不同：
  x2  0xfffffff0059f8670 → 新位置      w3  0xa528c → 0xcf95b
加载函数把 x2 存进集合结构原地使用（不复制），所以集合要常驻、连续。

放置：Sandbox __TEXT,__const 里 [0xfffffff0059df730, 0xfffffff005ac38a1) 有 0xe4171 字节，其中
  tvOS 平台 profile 0x188d9（sandbox_platform 之后无人引用）、tvOS 集合 0xa528c（本步改指后无人引用）
是死数据，夹着两块仍在用的：
  0x59f800c 起 0x664 字节（0x151 项表与几张小表，7 处 adrp+add 引用）
  0x5a9d900 起 0x25fa1 字节（第二份内置集合，0x65c28d8 一处 adrp+add + 大小）
把这两块搬走后整段连续，iOS 集合放在段首，0x664 块紧随其后（同在 Sandbox __TEXT，模 16 不变），
第二份集合放进 __PLK_TEXT_EXEC 的零填充（只读取，不执行；其后补 0xff 护栏）。这样集合不再占可执行区（Wi-Fi 驱动要用）。
构建时重扫全内核代码（adrp 配对）与 8 字节指针，确认整段除上述引用外无人指向。
"""
import json
import struct
from pathlib import Path

import numpy as np

from patches.device.n56.impl.common.macho import Kernel
from patches.device.n56.ios16.impl.kc.sandbox_platform import _adrp, _ios_kernel
from patches.device.n56.ios16.impl.kc.sep_support import allocate
from patches.device.n56.ios16.impl.kc.strip_tv import _targets

IOS_BLOB, IOS_SIZE = 0xfffffff0052537a0, 0xcf95b
IOS_HEADER = bytes.fromhex("008000ecba13040011010f010a00ea00")

ADRP, ADD = 0xfffffff0065c2be0, 0xfffffff0065c2be4
MOV, MOVK = 0xfffffff0065c2bf0, 0xfffffff0065c2bf4
OLD = {ADRP: 0xd0ffa1a2, ADD: 0x9119c042, MOV: 0x528a5183, MOVK: 0x72a00143}
NEW_SIZE = {MOV: 0x529f2b63, MOVK: 0x72a00183}   # mov w3, #0xf95b ; movk w3, #0xc, lsl #16

HOLE = (0xfffffff0059df730, 0xfffffff005ac38a1)
BLOCK, BLOCK_SIZE = 0xfffffff0059f800c, 0x664
BLOCK_REFS = (0xfffffff0065c2bac, 0xfffffff0065ccb9c, 0xfffffff0065ccbb8, 0xfffffff0065c8a28,
              0xfffffff0065c1cd4, 0xfffffff0065c7918, 0xfffffff0065d3b4c, 0xfffffff0065d5744)
SECOND, SECOND_SIZE, SECOND_REF = 0xfffffff005a9d900, 0x25fa1, 0xfffffff0065c28d8
MASK = (1 << 64) - 1


def _pair_target(word, add, pc):
    imm = (((word >> 5) & 0x7ffff) << 2) | ((word >> 29) & 3)
    page = ((pc & ~0xfff) + ((imm - (1 << 21) if imm >> 20 else imm) << 12)) & MASK
    return page + ((add >> 10) & 0xfff)


def _repoint(kernel, data, pc, old, new):
    """adrp xd ; add xd, xd, #lo12 → new（先核对它确实指向 old）。"""
    word, add = struct.unpack_from("<II", data, kernel.offset(pc, 8))
    if (word & 0x9f000000) != 0x90000000 or (add & 0xffc00000) != 0x91000000 \
            or (add >> 5) & 31 != word & 31 or add & 31 != word & 31 or _pair_target(word, add, pc) != old:
        raise ValueError(f"{pc:#x} 不是指向 {old:#x} 的 adrp+add")
    struct.pack_into("<II", data, kernel.offset(pc, 8), _adrp(pc, new, word & 31),
                     (add & ~(0xfff << 10)) | ((new & 0xfff) << 10))


def _references(kernel, lo, hi):
    """全内核（内核 + 全部 kext 代码）里 adrp 配对算出、落在 [lo, hi) 的地址，以及值在其中的 8 字节字。"""
    out = []
    for seg in kernel.segs:
        if seg["name"] not in ("__TEXT_EXEC", "__PLK_TEXT_EXEC") or not seg["fs"]:
            continue
        words = np.frombuffer(kernel.read(seg["vm"], seg["fs"]), dtype="<u4")
        for i in np.nonzero((words & 0x9f000000) == 0x90000000)[0]:
            i = int(i)
            pc = seg["vm"] + 4 * i
            page = _pair_target(int(words[i]), 0, pc)
            if page + 0x1000 <= lo or page >= hi:
                continue
            out += [(t, pc) for t in _targets(words, i, int(words[i]) & 31, page) if lo <= t < hi]
    values = np.frombuffer(kernel.data[:len(kernel.data) & ~7], dtype="<u8")
    out += [(int(values[p]), f"ptr@{int(p) * 8:#x}") for p in np.nonzero((values >= lo) & (values < hi))[0]]
    return out


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)

    def word(address):
        return struct.unpack_from("<I", data, kernel.offset(address, 4))[0]

    for address, old in OLD.items():
        if word(address) != old:
            raise ValueError(f"内置集合加载参数指令变化: {address:#x}")
    blob = _ios_kernel(work).read(IOS_BLOB, IOS_SIZE)
    if blob[:16] != IOS_HEADER:
        raise ValueError("iOS 内置 profile 集合头不对")

    # 整段除已知引用外无人指向（tvOS 集合的唯一引用是本步要改的 ADRP 处，平台 profile 已由 sandbox_platform 改走）
    known = set(BLOCK_REFS) | {SECOND_REF, ADRP}
    refs = _references(kernel, *HOLE)
    stray = [(hex(t), s if isinstance(s, str) else hex(s)) for t, s in refs if s not in known]
    if stray:
        raise ValueError(f"Sandbox __TEXT 待复用区还有别的引用: {stray[:8]}")
    for t, s in refs:
        if s == SECOND_REF and t != SECOND or s in BLOCK_REFS and not BLOCK <= t < BLOCK + BLOCK_SIZE:
            raise ValueError(f"{s:#x} 指向 {t:#x}，不在预期块内")

    block = kernel.read(BLOCK, BLOCK_SIZE)
    second = kernel.read(SECOND, SECOND_SIZE)
    target = HOLE[0]
    new_block = (target + IOS_SIZE + 15) & ~15 | (BLOCK & 15)
    if target & 15 or new_block + BLOCK_SIZE > HOLE[1]:
        raise ValueError("Sandbox __TEXT 放不下 iOS 集合 + 0x664 块")
    # 集合以 NUL 结尾：其后补非零护栏，免得后续按"全零即空闲"分配的步骤从这个 NUL 开始占位
    span = (SECOND_SIZE + 0x10 + 15) & ~15
    new_second = allocate(kernel, span)

    lo, hi = kernel.offset(HOLE[0]), kernel.offset(HOLE[1] - 1) + 1
    data[lo:hi] = bytes(hi - lo)
    data[kernel.offset(target):kernel.offset(target) + IOS_SIZE] = blob
    data[kernel.offset(new_block):kernel.offset(new_block) + BLOCK_SIZE] = block
    off = kernel.offset(new_second, span)
    data[off:off + span] = second + b"\xff" * (span - SECOND_SIZE)

    for pc in BLOCK_REFS:
        old = _pair_target(*struct.unpack_from("<II", data, kernel.offset(pc, 8)), pc)
        _repoint(kernel, data, pc, old, new_block + old - BLOCK)
    _repoint(kernel, data, SECOND_REF, SECOND, new_second)
    _repoint(kernel, data, ADRP, 0xfffffff0059f8670, target)
    for address, new in NEW_SIZE.items():
        struct.pack_into("<I", data, kernel.offset(address, 4), new)

    out = work / "kc.sandbox-collection.raw"
    out.write_bytes(data)
    report = dict(blob=hex(target), size=hex(IOS_SIZE), block=hex(new_block), second=hex(new_second),
                  hole=[hex(HOLE[0]), hex(HOLE[1])], output_kernel=str(out))
    (work / "sandbox-collection.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
