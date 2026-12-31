"""写系统卷，做法同 macOS 12（system/macos12/rootfs/base_stream.py）。"""
from patches.system.macos12.rootfs import base_stream


class BaseStream(base_stream.BaseStream):
    id = "rootfs.base_stream"
    note = "macOS 11.6 系统卷（排除 x86 缓存）"
