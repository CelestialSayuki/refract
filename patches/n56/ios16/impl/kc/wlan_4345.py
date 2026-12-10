"""tvOS 16.6 的 AppleBCMWLAN 驱动接上 N56 的 BCM4345（Wi-Fi）。

第 30 轮串口：PCIe 枚举、读芯片号都正常，停在 AppleBCMWLANChipManager 工厂
"Unknown/Unsupported chipNumber: 0x10F9"——tvOS 16 的工厂（PCIe 0xfffffff0065f8f2c）删掉了 4345 分支。
其余 4345 路径 16 都还在：PCI device-id 0x43ab → 0x10F9 的映射（0x660cd90），哈希表里 C-4345__s-B1 三项。

芯片管理器（15 J96 PCIe 与 16 PCIe 对照）：
  各芯片子类只覆写析构、getMetaClass 和 init；init 除 10 个指向本芯片配置表的 adrp+add 外逐条相同
  （15 的 4345 与 43452、16 的 43452 三者同构；16 只把几个标志字节挪了 1 字节，4345/43452 写的值一样）。
  配置表 0x210 字节，10 个指针在表内偏移固定；同一芯片 15 与 16 的表逐字节相同（43452、4350 都核对过）。
所以 4345 = 16 的 43452 管理器 + 15 的 4345 配置表。工厂"不支持"出口改成先判 0x10F9：调 16 的
withChip43452(0x10F9, arg)（init 记下芯片号 0x10F9），成功后把配置结构 [obj+0x18] 里 10 个表指针改成
4345 表。init 只存指针不读表内容，改写后与 15 的 4345 init 结果一致。

固件哈希：同 15（patches/n56/shared/impl/kc/j96/wifi.py）——16 的 Hashstore 与 15 J96 的同为 642 项、B1 三项摘要相同，
把三项换成 N56 原生固件（barbera.trx/clmb/txcb）的摘要和长度，不绕过镜像校验。
"""
import json
import struct
from pathlib import Path

from core.assembly import assemble
from patches.n56.shared.impl.kc.j96 import wifi as wifi15
from patches.n56.shared.impl.common.macho import Kernel
from patches.n56.shared.impl.kc.wifi import hashstore_patch as shared
from .sep_support import allocate, branch

REPO = next(p for p in Path(__file__).resolve().parents if (p / "core" / "target.py").is_file())
IOS15 = REPO / "ipsw/cache/derived/ios15-19H422"
J96 = IOS15 / "j96/kernel.raw"
N56_12 = IOS15 / "n56/kernel.raw"
FIRMWARE = IOS15 / "n56/firmware"

# 移植的设备：N61（iPhone 6）覆盖成 "N61"。芯片号与配置表完全相同，只有固件三件套
# （tempranillo 而非 barbera）、原生固件所在的 12.5.8 内核、以及 hashstore 基线摘要不同。
MODEL = "N56"


def _firmware():
    return FIRMWARE if MODEL == "N56" else IOS15 / MODEL.lower() / "firmware"


def _native_kernel():
    return N56_12 if MODEL == "N56" else IOS15 / MODEL.lower() / "kernel.raw"


def _hashes():
    return wifi15.model_hashes(MODEL)

UNSUPPORTED, OLD_WORD = 0xfffffff0065f900c, 0xd10083ff      # sub sp, sp, #0x20（工厂"不支持"出口）
WITH_43452 = 0xfffffff0066337f4
# 表到 +0x218：[cfg+0x78] 指向 +0x200 的 (偏移, 长度) 数组，init 写 [cfg+0x80]=3 条。只拷 0x210 时第 3 条落在 cave 外，
# 读到的是紧邻的字节（z10 起 Mesa 代码贴在后面 → config space 大小错，分配失败）。
TABLE_15_4345, TABLE_15_43452, TABLE_16_43452, TABLE_SIZE = 0xfffffff005a3ac4c, 0xfffffff005a3b104, 0xfffffff005accc9c, 0x218
# 16 的 43452 init：(adrp 地址, 表内偏移, 存放指令)
POINTERS = ((0xfffffff0066338c4, 0x000, 0xf900050b),   # str x11, [x8, #8]
            (0xfffffff0066338d8, 0x048, 0xf9000d0b),   # str x11, [x8, #0x18]
            (0xfffffff0066338ec, 0x0cc, 0xf900150b),   # str x11, [x8, #0x28]
            (0xfffffff0066338f8, 0x120, 0xf9001d0b),   # str x11, [x8, #0x38]
            (0xfffffff00663390c, 0x1c0, None), (0xfffffff006633914, 0x1c8, 0xa905310b),   # stp x11, x12, [x8, #0x50]
            (0xfffffff006633920, 0x1d0, None), (0xfffffff006633928, 0x1e0, 0xa906310b),   # stp x11, x12, [x8, #0x60]
            (0xfffffff006633934, 0x1f0, None), (0xfffffff00663393c, 0x200, 0xa907310b))   # stp x11, x12, [x8, #0x70]
CONFIG_LOAD = (0xfffffff0066338a8, 0xf9400e68)               # ldr x8, [x19, #0x18]

SOURCE = """
.text
.p2align 2
.globl _w
_w:
    mov w8, #0x10f9
    cmp w0, w8
    b.ne 2f
    stp x29, x30, [sp, #-16]!
    mov x29, sp
.globl _w_call
_w_call:
    nop
    cbz x0, 1f
    ldr x8, [x0, #0x18]
    adr x9, _table
    str x9, [x8, #8]
    add x10, x9, #0x48
    str x10, [x8, #0x18]
    add x10, x9, #0xcc
    str x10, [x8, #0x28]
    add x10, x9, #0x120
    str x10, [x8, #0x38]
    add x10, x9, #0x1c0
    add x11, x9, #0x1c8
    stp x10, x11, [x8, #0x50]
    add x10, x9, #0x1d0
    add x11, x9, #0x1e0
    stp x10, x11, [x8, #0x60]
    add x10, x9, #0x1f0
    add x11, x9, #0x200
    stp x10, x11, [x8, #0x70]
1:  ldp x29, x30, [sp], #16
    ret
2:  sub sp, sp, #0x20
.globl _w_resume
_w_resume:
    nop
.p2align 4
_table:
    .space 0x218
"""


def _adrp_add(kernel, pc):
    adrp, add = struct.unpack("<II", kernel.read(pc, 8))
    imm = (((adrp >> 5) & 0x7ffff) << 2) | ((adrp >> 29) & 3)
    page = (pc & ~0xfff) + ((imm - (1 << 21) if imm >> 20 else imm) << 12)
    if (adrp & 0x9f000000) != 0x90000000 or (add & 0xffc00000) != 0x91000000:
        raise ValueError(f"{pc:#x} 不是 adrp+add")
    return (page + ((add >> 10) & 0xfff)) & ((1 << 64) - 1), adrp & 31


def check_43452(kernel, j96):
    """16 的 43452 init 的表指针布局与 15 一致、表内容与 15 的 43452 表相同。"""
    if struct.unpack("<I", kernel.read(CONFIG_LOAD[0], 4))[0] != CONFIG_LOAD[1]:
        raise ValueError("43452 init 取配置结构的指令变了")
    for pc, offset, store in POINTERS:
        target, reg = _adrp_add(kernel, pc)
        if target != TABLE_16_43452 + offset:
            raise ValueError(f"43452 init {pc:#x} 不指向表 +{offset:#x}")
        if store is not None and struct.unpack("<I", kernel.read(pc + 8, 4))[0] != store:
            raise ValueError(f"43452 init {pc + 8:#x} 存放指令变了")
    if kernel.read(TABLE_16_43452, TABLE_SIZE) != j96.read(TABLE_15_43452, TABLE_SIZE):
        raise ValueError("16 与 15 的 43452 配置表不同")


def hashstore(kernel, data):
    """B1 三项换成设备原生固件摘要（与 15 相同的改法）。"""
    approved, _lengths = _hashes()
    files = wifi15.native_files(_firmware(), approved)
    wifi15.check_native(files, Kernel(_native_kernel()), approved)
    const = next(s for s in kernel.ksegments(wifi15.BUNDLE) if s["name"] == "__DATA_CONST")
    raw = kernel.read(const["vm"], const["vs"])
    magic = struct.pack("<Q", 0x68617368)
    hits = [const["vm"] + i - 0x10 for i in range(0, len(raw) - 7, 8) if raw[i:i + 8] == magic]
    if len(hits) != 1:
        raise ValueError(f"Hashstore 头不唯一: {hits}")
    header = hits[0]
    count = struct.unpack("<Q", kernel.read(header + 0x20, 8))[0]
    storage, allocation = wifi15.allocate_tail(kernel)
    view = Kernel.__new__(Kernel)
    view.__dict__.update(kernel.__dict__)
    view.data = bytes(data)
    out, report = shared.adapt(view, files, storage, header=header, expected_count=count,
                               approved=approved, resize_trx=True)
    shared.add_slide_slots(view, out, report["new_slide_slots"])
    return out, dict(header=hex(header), count=count, allocation=allocation,
                     edits=[dict(name=e["name"], new_digest=e["new_digest"]) for e in report["edits"]],
                     new_slide_slots=[hex(a) for a in report["new_slide_slots"]])


def build(input_path, output_dir):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel, j96 = Kernel(input_path), Kernel(J96)
    check_43452(kernel, j96)
    if struct.unpack("<I", kernel.read(UNSUPPORTED, 4))[0] != OLD_WORD:
        raise ValueError("芯片管理器工厂出口指令变了")

    src = work / "wlan_4345.S"
    src.write_text(SOURCE)
    code, labels = assemble(src, work / "wlan_4345.o")
    labels = {k.lstrip("_"): v for k, v in labels.items()}
    code = bytearray(code)
    code[labels["table"]:labels["table"] + TABLE_SIZE] = j96.read(TABLE_15_4345, TABLE_SIZE)
    base = allocate(kernel, len(code))
    struct.pack_into("<I", code, labels["w_call"], branch(base + labels["w_call"], WITH_43452, link=True))
    struct.pack_into("<I", code, labels["w_resume"], branch(base + labels["w_resume"], UNSUPPORTED + 4))

    data = bytearray(kernel.data)
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    struct.pack_into("<I", data, kernel.offset(UNSUPPORTED, 4), branch(UNSUPPORTED, base + labels["w"]))
    data, hs = hashstore(kernel, data)

    out = work / "kc.wlan-4345.raw"
    out.write_bytes(data)
    report = dict(cave=hex(base), table=hex(base + labels["table"]), size=hex(len(code)), hashstore=hs,
                  output_kernel=str(out))
    (work / "wlan-4345.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
