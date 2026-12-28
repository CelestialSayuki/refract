"""APFS 允许创建 VM 角色（role=0x8）的卷，给 macOS 的 dynamic_pager / swap 使用。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD, NEW = 0xf2820029, 0xf2820229    # movk x9, #0x1001 → #0x1011


class ApfsVmRole(KernelStep):
    id = "kc.apfs_vm_role"
    feature = "macos"
    note = "允许建 VM 角色卷"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "APFS_VM_ROLE")
        ed.write(site, OLD, NEW)
