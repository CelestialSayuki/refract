"""15：和 14 相同，取产品号的那次调用换成常量 0x1b（N69）。"""
from patches.device.t7000.rootfs import baseband_product


class BasebandProduct(baseband_product.BasebandProduct):
    id = "rootfs.baseband_product"
    edits = ((0x1bce272dc, "87510194", "60038052"),)      # bl _TelephonyRadiosGetProduct → mov w0, #0x1b
