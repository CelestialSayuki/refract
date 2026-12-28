"""15.8.8 的 installd 改哪里，做法见 shared/rootfs/installd_empty_containers.py。"""
from patches.shared.rootfs import installd_empty_containers


class InstalldEmptyContainers(installd_empty_containers.InstalldEmptyContainers):
    id = "rootfs.installd_empty_containers"
    site = (0x4b2c0, 0x4b344, 0xd9a18)
