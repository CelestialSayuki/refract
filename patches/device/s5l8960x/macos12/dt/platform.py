"""内核取自 iPadOS 15.8.8，设备树要补的属性和 15 相同。"""
from patches.system.ios15.dt import platform


class Platform(platform.Platform):
    id = "dt.platform"
    feature = "macos"
