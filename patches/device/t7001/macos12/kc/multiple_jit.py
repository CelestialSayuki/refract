"""MAP_JIT 允许多个区域（macOS 规则）。

iOS 版 xnu（8020）里 VM_MAP_IS_ALIEN() 恒为真，VM_MAP_POLICY_ALLOW_MULTIPLE_JIT() 因而恒为假：每个进程只能有一个
MAP_JIT 区域，第二次 mmap(MAP_JIT) 返回 EINVAL（munmap 之后也不行，jit_entry_exists 不清）。macOS 程序（.NET、可能还有
Java、V8 等）会建多个 JIT 区域，于是起不来：osu!lazer 报 "Failed to create CoreCLR, HRESULT: 0x8007000E"。

两处都按 macOS 的结果改（ALLOW_MULTIPLE_JIT 为真）：
1. vm_map_locate_space：if (vmkf_map_jit && map->jit_entry_exists) return KERN_INVALID_ARGUMENT
   tbz w21, #4（vmkf_map_jit）; ldrb w8, [x24, #0x95]; tbnz w8, #2（jit_entry_exists，_vm_map+0x94 第 10 位）→ mov w0, #4
2. vm_map_entry_insert：只有第一个 JIT 区域才标 used_for_jit（并置 jit_entry_exists）
   tbz w23, #4; ldr w10, [x19, #0x94]; tbnz w10, #0xa → 跳过 orr w9, w9, #0x800000（entry+0x48 used_for_jit）
两条 tbnz 都换成 nop。依据：xnu-8020.140.41 osfmk/vm/vm_map.c（2077–2085、16176–16180）、vm_map.h（611、1592–1636）。
"""
from patches.lib.kernel.step import KernelStep

NOP = 0xD503201F
SITES = (
    (0xfffffff007215360, 0x37100528),   # vm_map_locate_space：tbnz w8, #2, …215404（mov w0, #4）
    (0xfffffff00720fcfc, 0x375000CA),   # vm_map_entry_insert：tbnz w10, #0xa, …20fd14
)


class MultipleJit(KernelStep):
    id = "kc.multiple_jit"
    feature = "macos"
    note = "MAP_JIT 允许多个区域（.NET 等多 JIT 区域的 macOS 程序才能启动）"

    def edit(self, ctx, ed):
        for va, old in SITES:
            ed.write(va, old, NOP)
