"""APFS 1934：System/Data 按 DeviceTree 显式路径选卷，不依赖 KPF。"""
from core.patch import Patch
from patches.shared.impl.kc.boot_volumes import build


class BootVolumes(Patch):
    id = "kc.boot_volumes"
    layer = "kc"
    feature = "core"
    note = "APFS 1934 System/Data 的 vol.fs_spec 显式选择（非 KPF）"

    def apply(self, ctx, art):
        ctx.patch_reports[self.id] = report = build(art, ctx.wk("boot-volumes"), "ios15")
        return report["output_kernel"]
