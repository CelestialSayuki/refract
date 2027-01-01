"""16 的内核扩多少，做法见 device/t7001/kc/native_drivers.py。"""
from patches.device.t7001.kc import native_drivers


class NativeDrivers(native_drivers.NativeDrivers):
    id = "kc.native_drivers"
    code = 0x300000
