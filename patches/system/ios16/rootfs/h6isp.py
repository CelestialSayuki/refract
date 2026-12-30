"""16.7.16 的 iPad 缓存自带的 H6ISP 相机插件：和 15.8.8 那份同样要改两处，原因见 camera.py 的 _META_WIDTH、_NO_SUPERBUFFER。"""
import struct

from patches.system.ios16.rootfs.camera import _META_WIDTH, LIBRARY

SITES = tuple((offset, *_META_WIDTH) for offset in (0x5488, 0x1a124, 0x1a55c, 0x319e8, 0x31a5c)) + ((0x34938, 0x340001d9, 0x1400000e),)


def cache_edits(cache, sites=SITES):
    base = cache.images[LIBRARY].address
    return [(base + offset, struct.pack("<I", old), struct.pack("<I", new)) for offset, old, new in sites]
