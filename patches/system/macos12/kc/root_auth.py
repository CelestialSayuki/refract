"""跳过根卷认证（系统卷不封签）。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD, NEW = 0xd63f0100, 0xd2800000    # blr x8 → mov x0, #0


class RootAuth(KernelStep):
    id = "kc.root_auth"
    feature = "macos"
    note = "跳过根卷认证（系统卷不封签）"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "ROOT_AUTH")
        ed.write(site, OLD, NEW)
