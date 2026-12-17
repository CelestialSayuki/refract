"""task_policy_set(TASK_CATEGORY_POLICY) 按 macOS 语义：允许设置自己的 role，并放行 CONTROL/GRAPHICS_SERVER。

iOS 内核（!XNU_TARGET_OS_OSX）"不能改自己的 role"，自设直接 KERN_INVALID_ARGUMENT，且只认 FOREGROUND/
BACKGROUND/DEFAULT。WindowServer 启动时给自己设 TASK_GRAPHICS_SERVER（日志 "Setting TASK_CATEGORY_POLICY
returned error 4"），失败后建客户端连接端口用的 MPO_TG_BLOCK_TRACKING 只许 GRAPHICS_SERVER，mach_port_construct
被拒，所有客户端 SLSNewConnection 失败（loginwindow 退出 → WindowServer 关闭循环）。
macOS 对 CONTROL/GRAPHICS_SERVER 还要求 task == current_task 且特权，这里没有加这层检查。
"""
import struct

from core.patch import Patch
from patches.lib.kernel import Kernel

WORDS = (
    (0xfffffff0071a7788, 0x540007A0, 0xD503201F),   # current_task() == task 时 b.eq 返回 4 → nop
    (0xfffffff0071a77a4, 0x528010C9, 0x528013C9),   # 允许的 role 掩码 0x86 → 0x9e（加 3 CONTROL、4 GRAPHICS_SERVER）
)


class TaskRole(Patch):
    id = "kc.task_role"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "task_policy_set 的 TASK_CATEGORY_POLICY 允许自设 role、放行 GRAPHICS_SERVER（WindowServer 连接端口）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for va, old, new in WORDS:
            off = kernel.offset(va, 4)
            if struct.unpack_from("<I", data, off)[0] != old:
                raise ValueError(f"task_policy_set @ {va:#x} 原指令不符")
            struct.pack_into("<I", data, off, new)
        out = ctx.wk("kc.task-role.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
