"""A8X 的 GPU 驱动放进 16，做法见 device/t7001/rootfs/agx.py。"""
from patches.device.t7001.rootfs import agx
from patches.system.ios16.rootfs import gpu_compat


class Agx(agx.Agx):
    id = "rootfs.agx"
    gpu_compat = gpu_compat
