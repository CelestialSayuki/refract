"""设备树底包：原机设备树 + iOS 15 N66 的文件系统节点。"""
from core.patch import Patch
from patches.shared.impl.dt.dt_patch import build_native


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机/N66 iOS 15 设备树"

    def apply(self, ctx, art=None):
        return build_native(ctx)
