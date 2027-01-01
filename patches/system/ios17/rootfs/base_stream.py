"""和 16 相同，见 system/ios16/rootfs/base_stream.py。"""
from patches.system.ios16.rootfs import base_stream


class BaseStream(base_stream.BaseStream):
    id = "rootfs.base_stream"
