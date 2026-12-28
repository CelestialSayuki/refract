"""tvOS 16.6 的 A8 GPU 用户态驱动 AGXMetalA8 → 能在 8 Plus 16.7.16 用户态里加载的独立 dylib。"""
from patches.system.ios16.rootfs import agx


class Agx(agx.Agx):
    id = "rootfs.agx"
