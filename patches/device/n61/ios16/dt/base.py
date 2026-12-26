"""N61 原生设备树 + J97 15.8.8 文件系统节点（J97 是蜂窝版，有基带卷；和 J96 同一个 IPSW）。"""
from core.patch import Patch
from patches.shared.impl.dt.dt_patch import build_native


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "N61 设备树 + J97 15.8.8 文件系统节点"

    def apply(self, ctx, art=None):
        return build_native(ctx, ctx.donor("j97_dt"), renumber=True)
