"""内核取自 iPadOS 14.8，设备树要补的属性和 14 相同。"""
from patches.shared.dt import platform


class Platform(platform.Platform):
    id = "dt.platform"
    feature = "macos"
    versions = ()
