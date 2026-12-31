"""卷表的 System / Data 写明卷号。System 和 Data 是同一个卷：只写 System，做法同 macOS 12。"""
from patches.device.s5l8960x.macos12.dt import boot_volumes


class BootVolumes(boot_volumes.BootVolumes):
    id = "dt.boot_volumes"
