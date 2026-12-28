"""APFS 挂 role=Data 且未加密的卷时 panic("unencrypted data volume is not allowed")。

apfs_vfsop_mount：role==0x40 后 tbz 卷 flags bit0（未加密）跳过，否则落到 panic。
macOS 的 Data 不加密，把 tbz 改成无条件 b。
"""
from patches.lib.epitaxy import isa
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD = 0x3607e1a8                     # tbz w8, #0, TARGET


class ApfsUnenc(KernelStep):
    id = "kc.apfs_unenc"
    feature = "macos"
    note = "允许未加密 Data 卷"

    def edit(self, ctx, ed):
        cfg = _sites.load(ctx, "APFS_UNENC")
        ed.write(cfg["site"], OLD, isa.b(cfg["site"], cfg["target"]))
