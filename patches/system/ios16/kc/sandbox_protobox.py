"""关掉 tvOS 16.6 Sandbox 的 Protobox：exec 时按签名标识查 protobox 索引，一律当作没查到。

Protobox 是给"没有自己 sandbox profile 的平台二进制"套的限制 profile，集合与索引按 tvOS 的守护进程编写，
套在 iPhone 用户态上会拒掉大量正常操作（第 26 轮统一日志）：
- CloudKeychainProxy deny syscall-mach 16（mach_port_allocate）→ __THE_SYSTEM_HAS_NO_PORT_SETS_AVAILABLE__
- datamigrator / contextstored deny syscall-mach 40 → IOHIDEventSystemClientActivate 空指针
- splashboardd / UserEventAgent deny mach-lookup com.apple.backboard.hid.services，contextstored deny locationd/tccd 等

索引只在 hook..execve 一处查（0xfffffff0065da444 ldr x23, [protobox_index]）。
把紧随其后的 `cbz x23, <空索引>` 改成 `b <未命中>`（0xfffffff0065da794，树里遍历不到时的同一出口）。
进程自己的 sandbox profile 和平台 profile 不受影响。
"""
from patches.lib.epitaxy import isa
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff0065da448
OLD = 0xb4001ab7                  # cbz x23, 0xfffffff0065da79c
NOT_FOUND = 0xfffffff0065da794    # ldr x8, [sp, #0x60]（索引遍历未命中的出口）


class SandboxProtobox(KernelStep):
    id = "kc.sandbox_protobox"
    note = "关 Protobox"

    def edit(self, ctx, ed):
        ed.write(SITE, OLD, isa.b(SITE, NOT_FOUND))
