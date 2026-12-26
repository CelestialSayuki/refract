"""内存紧张时先换出、换不动了再杀进程（照 macOS），不再一判定“该换出”就叫醒 jetsam。

compressor_needs_to_swap（0x…71ee324）在 CONFIG_JETSAM 的内核里判定该换出后走的是：
    if (should_swap || vm_compressor_low_on_space()) {
        叫醒 jetsam（按有无 thrashing、压缩器是否将满，原因取 VM compressor thrashing / space shortage / FC thrashing）；
        should_swap = FALSE;
    }
也就是说只要该换出就杀进程，真正换出只剩“段太碎”那一条路。上机（presse 填 1 GB，2026-12-22）：交换区用量为 0 时
就以 fc-thrashing 杀了 111 个进程。macOS（没有 CONFIG_JETSAM）同一处直接返回 TRUE 去换出。

这里在判定之后插一段：压缩器没到告警线（同函数里 low_on_space 的两个比较），且还能再建交换文件或现有文件里还有
16 MB 以上空位，就返回 TRUE（跳到函数里已有的计数并返回 1 的出口）；否则照原路径叫醒 jetsam。
代码放在函数自己的地方，不占内核仅剩的空闲代码区：叫醒 jetsam 的循环按原因写了三份，其中“VM compressor thrashing”
那份（0x…71ee5a4，正好 96 字节）让给新代码，它的入口条件跳转改成总是走另外两份的判断（space shortage / FC thrashing），
只差日志里的原因。
按可用页数触发的 vm-pageshortage、单进程上限等其他 jetsam 路径都不动，仍是兜底。配合 kc.swap_files（640 MB → 4 GB）。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.kernel import kcc
from patches.lib.kernel.image import Kernel

SOURCE = Path(__file__).with_name("swap_first.S")
SITE = 0xfffffff0071ee588                      # should_swap 为真的汇合点
SHOULD_SWAP = 0xfffffff0071ee7e0               # 计数 +1，返回 1
FLAG_PAGE = 0xfffffff00785c000
ROOM, ROOM_END = 0xfffffff0071ee5a4, 0xfffffff0071ee604     # 让出的那份循环
SKIP, SKIP_TO = 0xfffffff0071ee5a0, 0xfffffff0071ee660       # cbz w8, …660 → b …660
FINGERPRINTS = {
    0xfffffff0071ee340: 0xB0003095,            # adrp x21, 0x…77ff000
    SITE: 0xD0003368,                          # adrp x8, 0x…785c000
    SITE + 4: 0x395F7109,                      # ldrb w9, [x8, #0x7dc]
    SKIP: 0x34000608,                          # cbz w8, 0x…71ee660
    ROOM: 0xD00033C8,                          # adrp x8, 0x…7868000
    ROOM_END - 4: 0x14000063,                  # b 0x…71ee78c
    0xfffffff0071ee610: 0xB944C2A9,    # ldr w9, [x21, #0x4c0]
    SHOULD_SWAP: 0xF0003248,                   # adrp x8, 0x…7839000
    0xfffffff0071ee7f0: 0x52800020,            # mov w0, #1
}


class SwapFirst(Patch):
    id = "kc.swap_first"
    layer = "kc"
    feature = "macos"
    settings = {"kernel_more_swap": True}
    switch = "kernel_more_swap"
    requires = ("kc.j81_clean",)
    note = "内存紧张时先用交换区，用尽才杀进程（照 macOS）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        for va, word in FINGERPRINTS.items():
            if struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0] != word:
                raise ValueError(f"compressor_needs_to_swap @ {va:#x} 原指令不符")
        symbols = {"kernel_should_swap": SHOULD_SWAP, "kernel_kill": SITE + 4, "kernel_flag_page": FLAG_PAGE}
        objs = kcc.compile_sources([SOURCE], Path(ctx.wk("swap_first")))
        code, data_size, labels = kcc.link(objs, ROOM, 0, symbols)
        if data_size or labels["hk_swap_first"] != ROOM or len(code) > ROOM_END - ROOM:
            raise ValueError("新代码放不进让出的位置")
        data = bytearray(kernel.data)
        for site, target in ((SITE, ROOM), (SKIP, SKIP_TO)):
            struct.pack_into("<I", data, kernel.offset(site, 4), 0x14000000 | (target - site) >> 2 & 0x3ffffff)   # b
        off = kernel.offset(ROOM, len(code))
        data[off:off + len(code)] = code
        out = ctx.wk("kc.swap-first.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
