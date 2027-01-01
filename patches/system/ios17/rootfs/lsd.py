"""和 16 相同，见 system/ios16/rootfs/lsd.py。"""
from patches.system.ios16.rootfs import lsd


class Lsd(lsd.Lsd):
    id = "rootfs.lsd"
