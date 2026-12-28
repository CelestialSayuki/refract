"""APFS 按设备树的显式路径挂 System / Data，与 N56 的 15 相同。"""
from patches.system.ios15.kc.boot_volumes import BootVolumes as Base


class BootVolumes(Base):
    id = "kc.boot_volumes"
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy")
