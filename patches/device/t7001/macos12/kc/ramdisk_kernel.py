"""SSH ramdisk 内核（15.8.8，与系统同一内核）的设备补丁：SSHRD 生成时以 __main__ 原地改 raw。

1. apfs_unenc：允许挂未加密的 Data 卷。
2. rootless：macOS 跑过后 rootless-init 给 /System 等打了 restricted 标志，iOS 的 Sandbox（rootless.c）在 ramdisk 里
   照样拦写入（tar 覆盖 DSC/fairplayd 等 EPERM、chflags 也清不掉），重部署 userland 就写不进去。
   Sandbox 取 vnode 的 rootless 存储类时先看 va_flags 是否带 SF_RESTRICTED/SF_NOUNLINK/0x80：都没有就当普通文件。
   把这个判断改成无条件"普通文件"——只影响 ramdisk，macOS 启动用的是另一个 KC。
"""
import struct

from patches.device.t7001.macos12.kc import kc_sites
from patches.system.macos12.kc import apfs_unenc
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import isa

ROOTLESS_SITE, ROOTLESS_TARGET = 0xfffffff00690b3dc, 0xfffffff00690b53c
ROOTLESS_OLD = 0x54000B00                     # b.eq ROOTLESS_TARGET（tst flags, #0x180080）
ROOTLESS_NEW = isa.b(ROOTLESS_SITE, ROOTLESS_TARGET)


def patch(path):
    apfs_unenc.patch(path, path, **kc_sites.APFS_UNENC)
    kernel = Kernel(path)
    data = bytearray(kernel.data)
    off = kernel.offset(ROOTLESS_SITE, 4)
    word = struct.unpack_from("<I", data, off)[0]
    if word not in (ROOTLESS_OLD, ROOTLESS_NEW):
        raise ValueError("Sandbox rootless 检查点变化")
    struct.pack_into("<I", data, off, ROOTLESS_NEW)
    with open(path, "wb") as f:
        f.write(data)


if __name__ == "__main__":
    import sys
    patch(sys.argv[1])
