"""APFS 挂载时把根卷组的 Data 认出来：卷组互联位 + MNTK_SYSTEM/MNTK_SYSTEMDATA，VM 卷置 swap（照 macOS 12 apfs）。"""
from core.patch import Patch


class ApfsVolumeGroupData(Patch):
    id = "kc.apfs_volume_group_data"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "APFS 识别根卷组的 Data（互联位、MNTK_SYSTEMDATA）与 VM 卷（swap）"

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.apfs_volume_group_data import build
        return build(ctx, art)
