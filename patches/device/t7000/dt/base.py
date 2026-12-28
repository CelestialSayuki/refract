"""设备树底包：原机设备树 + 新系统的文件系统节点。"""
from core.patch import Patch
from patches.shared.dt.dt_patch import build_native


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机设备树 + 新系统的文件系统节点"

    def apply(self, ctx, art=None):
        version, mounts = ctx.t["version"], ctx.t["mounts"]
        if version == "ios13":                  # 13 没有 dt.boot_volumes，卷号在这里写好
            return build_native(ctx, volumes=(mounts["system_b"], mounts["data_b"]))
        if version == "ios16":                  # 节点取 J97 的 15.8.8：蜂窝版，有基带卷；和 J96 同一个 IPSW
            return build_native(ctx, ctx.donor("j97_dt"), renumber=True)
        return build_native(ctx)
