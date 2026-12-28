"""内核代用户访存时遇到"其他"类型的中止：有恢复入口就走恢复，不再整机 panic。

LSE 模拟（kc.macos_lse_emul）在 EL1 用 LDAXR/STLXR 访问用户地址。地址映射成不带缓存（Metal 的 write-combined 缓冲、
IOSurface 的 inhibit/write-combine 模式）时，独占访问会中止。xnu 的 handle_kernel_abort 只有缺页和对齐两种会去看
copyio 恢复表，其余一律 "Kernel data abort" panic，所以普通用户程序一条 LSE 指令就能让整机重启。
A8X 上报的是外部中止（FSC 0x10），M5 是 0x35。Mac 上同一条指令只是给程序一个 SIGBUS（M5 上核对过）；这里恢复后走原来的未定义指令路径，程序收到 SIGILL。

改法：两条跳去 panic 的分支改到对齐中止的处理（有恢复入口就恢复，没有照样 panic）。恢复入口按 PC 查表，
只有 copyio 和模拟的 LL/SC 区间有。
"""
import struct

from patches.lib.kernel.step import KernelStep

ALIGN = 0xfffffff00728bb38              # cbz x21, panic；否则恢复
SITES = {
    0xfffffff00728b930: (0x7100851F, None),                     # cmp w8, #0x21
    0xfffffff00728b934: (0x54003688, 0x54001028),               # b.hi panic → b.hi ALIGN
    0xfffffff00728bb30: (0xF100851F, None),                     # cmp x8, #0x21
    0xfffffff00728bb34: (0x54002681, 0xD503201F),               # b.ne panic → nop，落到 ALIGN
    ALIGN: (0xB4002A15, None),
}


class AbortRecover(KernelStep):
    id = "kc.abort_recover"
    feature = "macos"
    note = "内核代用户访存遇到其他中止时走恢复表（LSE 模拟碰到不带缓存的内存不再 panic）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        for va, (old, new) in SITES.items():
            if struct.unpack("<I", kernel.read(va, 4))[0] != old:
                raise ValueError(f"handle_kernel_abort 指纹不符 @ {va:#x}")
            if new is not None:
                struct.pack_into("<I", data, kernel.offset(va, 4), new)
