"""macOS 用户态里按 Apple Silicon 布局写死、iPad 上不成立的地方（容器层级本身见 t7001 kc/apfs_container_scheme.py）。

mount_phase_one 挂 iSC 容器里的 xART 卷（Apple Silicon 才有）失败即退出；改成和 Update 一样不致命。
wait_for_node（所有按角色/路径等 IOKit 节点的统一入口）每次 CFRunLoopRunInMode 等 3 秒、重试 10 次，
iPad 上不存在的节点（iSC 容器的 Log/Preboot/Hardware）各白等 30 秒，mount-phase-1 共 90 秒。
已存在的节点在进循环前的查找里就命中；runloop 在节点发布时提前返回，重试没有意义：
只等一次 0.25 秒（不重试），迟发布的节点照样接得住，不存在的节点合计 0.75 秒。
mount -P 2 按 sysctl vfs.generic.apfs.rosp 判断根是否 ROSV，是才 exec `apfs_boot_util 2`（挂 Data、缝 firmlink），
否则只把根 update 成读写。iOS 内核的 APFS 没有这个 sysctl，Data 永远没人挂；改成总走 apfs_boot_util 2。
"""
import struct

BASE = 0x100000000
XART = 0x100003D28              # mount_by_role(xarts, 0x100) 返回后：cbz w0 → b（总当成功）
XART_OLD, XART_NEW = 0x34000140, 0x1400000A
WAIT = 0x100002958              # wait_for_node：fmov d0, #3.0（CFRunLoopRunInMode 超时）
WAIT_OLD, WAIT_NEW = 0x1E611000, 0x1E6A1000     # → fmov d0, #0.25
RETRY = 0x100002934             # mov w28, #10（重试次数）→ #1
RETRY_OLD, RETRY_NEW = 0x5280015C, 0x5280003C


def apfs_boot_util(data):
    at = XART - BASE
    if struct.unpack_from("<I", data, at)[0] != XART_OLD:
        raise ValueError("apfs_boot_util 不是 21G115 版本")
    struct.pack_into("<I", data, at, XART_NEW)
    for va, old, new in ((WAIT, WAIT_OLD, WAIT_NEW), (RETRY, RETRY_OLD, RETRY_NEW)):
        if struct.unpack_from("<I", data, va - BASE)[0] != old:
            raise ValueError("apfs_boot_util 不是 21G115 版本")
        struct.pack_into("<I", data, va - BASE, new)


ROSP = 0x100002400              # sysctlbyname("vfs.generic.apfs.rosp") 返回后：cbnz w0 → 跳过
ROSP_OLD, ROSP_NEW = 0x35000A40, 0x14000003     # → b 0x10000240c（mov w0, #2; exec apfs_boot_util）


def mount(data):
    if struct.unpack_from("<I", data, ROSP - BASE)[0] != ROSP_OLD:
        raise ValueError("mount 不是 21G115 版本")
    struct.pack_into("<I", data, ROSP - BASE, ROSP_NEW)


FIXUPS = {
    "System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_boot_util": apfs_boot_util,
    "sbin/mount": mount,
}
