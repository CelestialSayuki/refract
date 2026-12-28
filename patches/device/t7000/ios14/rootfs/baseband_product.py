"""14：把取产品号的那次调用换成常量 0x1b（N69，iPhone SE）：硬件配置 3，同样是 Mav10 射频。这份缓存只有本机用。
"""
from patches.device.t7000.rootfs import baseband_product


class BasebandProduct(baseband_product.BasebandProduct):
    id = "rootfs.baseband_product"
    edits = ((0x1ae4bfb6c, "7d000194", "60038052"),)      # bl _TelephonyRadiosGetProduct → mov w0, #0x1b
