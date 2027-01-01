"""和 16 相同，见 system/ios16/dt/platform.py。"""
from patches.system.ios16.dt import platform


class Platform(platform.Platform):
    id = "dt.platform"
