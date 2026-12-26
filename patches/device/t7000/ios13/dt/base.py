"""设备树底包：原机设备树 + iOS 13 iPhone 的文件系统节点。"""
from core.patch import Patch
from patches.shared.impl.dt.dt_patch import build_native


class DtBase(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机设备树 + iPhone 13.7 的文件系统节点"

    def apply(self, ctx, art=None):
        return build_native(ctx)
