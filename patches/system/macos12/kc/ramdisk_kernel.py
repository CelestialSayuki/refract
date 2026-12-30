"""SSH ramdisk 内核（15.8.8，与系统同一内核）的设备补丁：SSHRD 生成时以 __main__ 原地改 raw。

1. apfs_unenc：允许挂未加密的 Data 卷。
2. rootless：macOS 跑过后 rootless-init 给 /System 等打了 restricted 标志，iOS 的 Sandbox（rootless.c）在 ramdisk 里
   照样拦写入（tar 覆盖 DSC/fairplayd 等 EPERM、chflags 也清不掉），重部署 userland 就写不进去。
   Sandbox 取 vnode 的 rootless 存储类时先看 va_flags 是否带 SF_RESTRICTED/SF_NOUNLINK/0x80：都没有就当普通文件。
   把这个判断改成无条件"普通文件"——只影响 ramdisk，macOS 启动用的是另一个 KC。
"""
from core import target
from patches.system.macos12.kc import apfs_unenc, kc_sites
from patches.lib.kernel.image import Editor, Kernel
from patches.lib.kernel.same_build import locator
from patches.lib.epitaxy import isa

ROOTLESS_SITE, ROOTLESS_TARGET = 0xfffffff00690b3dc, 0xfffffff00690b53c
ROOTLESS_OLD = 0x54000B00                     # b.eq ROOTLESS_TARGET（tst flags, #0x180080）


def patch(path, board):
    """board：机型代号；地址按 Air 2 的内核写，别的机型换算。"""
    ed = Editor(Kernel(path))
    at = locator(target.load(f"{board}-macos12")).translate
    apfs, site, over = at((kc_sites.APFS_UNENC, ROOTLESS_SITE, ROOTLESS_TARGET))
    ed.write(apfs["site"], apfs_unenc.OLD, isa.b(apfs["site"], apfs["target"]))
    ed.write(site, ROOTLESS_OLD, isa.b(site, over))
    with open(path, "wb") as f:
        f.write(ed.data)


if __name__ == "__main__":
    import sys
    patch(sys.argv[1], target.current())
