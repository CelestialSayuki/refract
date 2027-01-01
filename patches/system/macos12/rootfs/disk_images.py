"""hdiutil 挂载磁盘映像：总走内核里的驱动。

iOS 内核的 com.apple.driver.DiskImages 只有"内核自己读映像"那一半（KernelBacked），没有 macOS 默认用的、由
diskimages-helper 在用户态读的那一半，hdiutil attach 一律报 kIOReturnUnsupported（"Operation not supported"）。
Finder 双击走 DiskImages2，不受影响。

-[… _checkForInKernelMounting] 决定走哪一半，默认设置 disable-kernel-mounting 是 true。改成总是返回 1，
等于设了环境变量 com_apple_hdid_kernel；不支持的格式照旧退回用户态那一半，再报原来的错。
能挂：UDRW、UDRO、UDZO、ULFO（HFS+、APFS）。仍不能挂：UDBZ、sparseimage、sparsebundle、加密、带 -shadow；
hdiutil create -srcfolder 要先挂临时 sparse 映像，也不行。
"""
import struct

BASE = 0x100000000
CHECK = 0x10000CEEC
OLD = (0xD503237F, 0xA9BD57F6)      # pacibsp；stp x22, x21, [sp, #-0x30]!
NEW = (0x52800020, 0xD65F03C0)      # mov w0, #1；ret
NAME = "System/Library/PrivateFrameworks/DiskImages.framework/Versions/A/Resources/diskimages-helper"


def diskimages_helper(data):
    words = struct.unpack_from("<2I", data, CHECK - BASE)
    if words == NEW:
        return
    if words != OLD:
        raise ValueError("diskimages-helper 不是 21G115 版本")
    struct.pack_into("<2I", data, CHECK - BASE, *NEW)


FIXUPS = {NAME: diskimages_helper}
