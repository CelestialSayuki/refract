"""N66 的 backboardd：忽略集成在触摸控制器里的接近传感器服务。"""
from patches.system.ios16.rootfs import backboardd


class Backboardd(backboardd.Backboardd):
    id = "rootfs.backboardd"
