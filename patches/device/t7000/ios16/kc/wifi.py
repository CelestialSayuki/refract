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

固件哈希表和 13～15 一样换成原机固件的（kc/wifi.py）。
"""
import struct
from pathlib import Path

from core import firmware
from core.assembly import assemble_labels
from patches.device.t7000.kc import wifi
from patches.lib.model import device_model, hw
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Editor, Kernel, write_output
from patches.lib.epitaxy import isa
from patches.lib.kernel.step import KernelStep

J96 = "j96-19H422/kernel.raw"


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
    if (adrp & 0x9f000000) != 0x90000000 or (add & 0xffc00000) != 0x91000000:
        raise ValueError(f"{pc:#x} 不是 adrp+add")
    return isa.adr_target(adrp, pc) + ((add >> 10) & 0xfff), adrp & 31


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


def build(input_path, output_dir, model):
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    kernel, j96 = Kernel(input_path), Kernel(firmware.get(J96))
    check_43452(kernel, j96)
    src = work / "wifi.S"
    src.write_text(SOURCE)
    code, labels = assemble_labels(src, work)
    code[labels["table"]:labels["table"] + TABLE_SIZE] = j96.read(TABLE_15_4345, TABLE_SIZE)
    base = allocate_prelink(kernel, len(code))
    isa.fix(code, labels, "w_call", base, WITH_43452)
    isa.fix(code, labels, "w_resume", base, UNSUPPORTED + 4, isa.b)
    ed = Editor(kernel)
    ed.place(base, code)
    ed.write(UNSUPPORTED, OLD_WORD, isa.b(UNSUPPORTED, base + labels["w"]))
    out = write_output(work, "kc.wifi.raw", ed.data)
    data, files = wifi.adapt(Kernel(out), firmware.get(f"{model.lower()}-16H88/wifi"), hw(model)["wifi_firmware"])
    return dict(caves=ed.caves, firmware=files, output_kernel=write_output(work, "kc.wifi.raw", data))


class Wifi(KernelStep):
    id = "kc.wifi"
    feature = "wifi"
    after = ("kc.strip", "kc.sandbox_collection")
    note = "BCM4345 芯片分派与 B1 固件"

    def build(self, ctx, source, work):
        return build(source, work, device_model(ctx))
