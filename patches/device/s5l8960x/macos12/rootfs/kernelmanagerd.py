"""kernelmanagerd 只做查询，和 iPadOS 的 driverkitd 并存（macOS 12.6 21G115 偏移）。"""
import plistlib

from patches.lib.userland import arm64e, macho_patch

BINARY = "usr/libexec/kernelmanagerd"
DAEMON = "System/Library/LaunchDaemons/com.apple.kernelmanagerd.plist"
PING = (0x1D2710, b"com.apple.KernelManagementPingServer", b"com.refract.kmd.KernelMgmtPingServer")
DROPPED_ENTITLEMENTS = ("com.apple.private.security.iocatalog-management",
                        "com.apple.private.security.kext-collection-management",
                        "com.apple.private.security.kext-management",
                        "com.apple.private.spawn-driver")
PATCHES = {BINARY: (PING,)}


def apply(rel, data):
    macho_patch.edit(data, PATCHES[rel], rel)
    if not arm64e.entitlements(data).get("com.apple.private.kernel.get-kext-info"):
        raise ValueError(f"{rel} 没有 get-kext-info 授权")
    arm64e.remove_entitlements(data, DROPPED_ENTITLEMENTS)


def daemon(mac_plist):
    plist = plistlib.loads(mac_plist)
    plist.pop("_PanicOnCrash", None)
    services = plist["MachServices"]
    services.pop(PING[1].decode())
    services[PING[2].decode()] = True
    return plistlib.dumps(plist)
