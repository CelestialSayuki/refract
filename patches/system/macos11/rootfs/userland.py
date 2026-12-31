"""arm64e 用户态改写成 ARMv8.0，做法同 macOS 12；11.6 自己的修补表见 fixups.py。"""
from patches.system.macos12.rootfs import userland


class Userland(userland.Userland):
    id = "rootfs.userland"
