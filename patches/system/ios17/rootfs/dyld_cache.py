"""和 16 相同，见 system/ios16/rootfs/dyld_cache.py。"""
from patches.system.ios16.rootfs import dyld_cache


class DyldCache(dyld_cache.DyldCache):
    id = "rootfs.dyld_cache"
