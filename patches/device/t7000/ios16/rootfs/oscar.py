"""将 J96 19H422 的 oscard 和 N56 固件移植到 System16。"""
from patches.system.ios16.rootfs import oscar


class Oscar(oscar.Oscar):
    id = "rootfs.oscar"
