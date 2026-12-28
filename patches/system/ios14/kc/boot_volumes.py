"""14.8 APFS 按 DeviceTree 的显式路径挂载 System/Data。"""
from patches.system.ios14.kc.adapter import Transform
from patches.shared.kc.boot_volumes import adapt


class BootVolumes(Transform):
    id = "kc.boot_volumes"
    note = "独立 System/Data 卷选择"

    def transform(self, ctx, kernel):
        return adapt(kernel, "ios14")
