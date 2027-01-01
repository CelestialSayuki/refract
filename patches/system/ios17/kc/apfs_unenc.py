"""允许未加密 Data 卷，原因见 system/ios16/kc/apfs_unenc.py。"""
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff006b55624      # tbnz w8, #0, panic("unencrypted data volume is not allowed")
OLD, NEW = 0x370000a8, 0xd503201f


class ApfsUnenc(KernelStep):
    id = "kc.apfs_unenc"
    note = "允许未加密 Data 卷"

    def edit(self, ctx, ed):
        ed.write(SITE, OLD, NEW)
