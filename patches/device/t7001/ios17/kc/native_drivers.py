"""17 的内核扩多少，做法见 device/t7001/kc/native_drivers.py。"""
from patches.device.t7001.kc import native_drivers


class NativeDrivers(native_drivers.NativeDrivers):
    id = "kc.native_drivers"
    code = 0x500000             # 比 16 多 2 MB：沙盒数据（约 1.4 MB，system/ios17/kc/sandbox.py）也放这里
