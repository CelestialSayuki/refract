"""配件串口、USB OHCI 的匹配名，和 A7 装 15 相同。"""
from patches.device.s5l8960x.dt import compatible


class Compatible(compatible.Compatible):
    id = "dt.compatible"
    feature = "macos"
    versions = ()
