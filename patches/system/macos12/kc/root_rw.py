"""允许根卷 update 成读写（KPF rootful 同款）。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites


class RootRw(KernelStep):
    id = "kc.root_rw"
    feature = "macos"
    note = "允许根卷 update 成读写（KPF rootful 同款）"

    def edit(self, ctx, ed):
        for va, old, new in _sites.load(ctx, "ROOT_RW"):
            ed.write(va, old, new)
