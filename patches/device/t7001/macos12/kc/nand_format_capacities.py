"""NAND 块设备的 doGetFormatCapacities 补空指针判断（macOS 的 diskutil/磁盘工具查整盘会 panic）。

IOBlockStorageDriver::getFormatCapacities 先以 (NULL, 0) 调设备的 doGetFormatCapacities（vtable +0x618）问条目数，
J81 NAND 设备的实现不判空，直接把 块数×块大小 写进 [x1] → 写 NULL，内核 data abort。iOS 用户态从不发
DKIOCGETFORMATCAPACITIES，macOS 的 `diskutil info disk0`、磁盘工具选中整块盘都会发。
改法：函数开头 x1 为空就跳到返回 1（一个容量条目）；占用的是仅调试标志打开时才走的日志分支（日志不再打印）。
"""
from patches.lib.kernel.step import KernelStep

SITES = (
    (0xfffffff005fb694c, 0xB000CF48, 0xB40001B3),   # adrp x8, 调试标志 -> cbz x19(capacities), 返回 1
    (0xfffffff005fb6950, 0x9134A108, 0x14000009),   # add x8, ... -> b 写容量
)


class NandFormatCapacities(KernelStep):
    id = "kc.nand_format_capacities"
    feature = "macos"
    note = "NAND 块设备 doGetFormatCapacities 判空（diskutil/磁盘工具查整盘不再 panic）"

    def edit(self, ctx, ed):
        for va, old, new in SITES:
            ed.write(va, old, new)
