"""M8 协处理器：15.8.8 的 oscard 和 J81 的固件，做法见 system/ios16/rootfs/oscar.py。"""
from patches.system.ios16.rootfs import oscar


class Oscar(oscar.Oscar):
    id = "rootfs.oscar"
    versions = ("ios16", "ios17")
    firmware = "usr/standalone/firmware/oscar/coremotion-oscar2-ipad5b.image"
