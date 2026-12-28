"""APFS 2142 挂 Data 卷时 panic("unencrypted data volume is not allowed")（apfs_vfsops.c:2674）。

apfs_vfsop_mount：不是特许环境（0x6b57638 返回 0）且 role==Data(0x40) 且卷 flags bit0（未加密）
时 tbnz 跳 panic。Data16 先不加密，把这条 tbnz 改成 nop。
"""
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff006b9cfb8      # tbnz w8, #0, panic
OLD, NEW = 0x37001368, 0xd503201f


class ApfsUnenc(KernelStep):
    id = "kc.apfs_unenc"
    note = "允许未加密 Data 卷"

    def edit(self, ctx, ed):
        ed.write(SITE, OLD, NEW)
