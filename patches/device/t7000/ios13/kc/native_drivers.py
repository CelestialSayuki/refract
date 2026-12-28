"""13 紧跟在启动补丁后面：其余步骤都按内容或现有地址找位置。"""
from patches.device.t7000.kc import native_drivers


class NativeDrivers(native_drivers.NativeDrivers):
    id = "kc.native_drivers"
    versions = ()
    after = ("kc.kernel64patcher", "kc.checkra1n")
