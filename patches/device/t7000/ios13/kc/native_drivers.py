"""13 放在其他步骤前面：后面的步骤都按内容或现有地址找位置。"""
from patches.device.t7000.kc import native_drivers


class KcNativeDrivers(native_drivers.KcNativeDrivers):
    id = "kc.native_drivers"
    versions = ()
    after = ()
