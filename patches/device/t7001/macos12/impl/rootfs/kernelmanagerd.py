"""kernelmanagerd 只做查询，和 iPadOS 的 driverkitd 并存。偏移是改写层 arm64e 瘦二进制的文件偏移。

KextManagerCreateURLForBundleIdentifier（磁盘工具、"关于本机 → 储存空间"按 IOMediaIcon 的 bundle id 找
IOStorageFamily.kext 取图标）在 sysctl hw.use_kernelmanagerd 为 1 时走 KernelManagement → kernelmanagerd，
为 0 时走 kextd 的 MIG 老接口，这里没人接，返回空 → 磁盘没图标。iOS 内核的 hw.use_kernelmanagerd 只在
fileset 内核上恒 1，否则取 boot-arg kernelmanagerd（systems/macos12.py 加了 kernelmanagerd=1），launchd 的
LimitLoadToHardware 也认它。kernelmanagerd 按内核报的已加载 kext（要 get-kext-info，原版授权里有）答路径，
iOS 内核的 IOStorageFamily 记的就是 /System/Library/Extensions/IOStorageFamily.kext。

冲突点：
- 它签入的 com.apple.KernelManagementPingServer 带 HostSpecialPort 15（内核让守护进程拉起 dext 的口），
  这里由 iPadOS 的 driverkitd 持有（ipados.py 换的）。名字改成私有的、plist 去掉 HostSpecialPort；
  不声明的话签入失败 main.swift 直接 fatal。
- 去掉往内核送 personality、装载 KC、加载 kext、拉起 dext 的授权：它会把 macOS 的 dext personality
  （HID、串口、UVC）塞进 iOS 内核的 IOCatalogue，再由 driverkitd 去找 macOS 的 dext。没有这些授权时
  内核拒绝（"not entitled to manage file sets"），它记一条错误照常提供查询（已在设备上验证）。
- 去掉 _PanicOnCrash（连续崩溃就 panic）。
"""
import plistlib

from patches.lib import arm64e

BINARY = "usr/libexec/kernelmanagerd"
DAEMON = "System/Library/LaunchDaemons/com.apple.kernelmanagerd.plist"
PING = (0x1D2710, b"com.apple.KernelManagementPingServer", b"com.refract.kmd.KernelMgmtPingServer")
DROPPED_ENTITLEMENTS = ("com.apple.private.security.iocatalog-management",
                        "com.apple.private.security.kext-collection-management",
                        "com.apple.private.security.kext-management",
                        "com.apple.private.spawn-driver")
PATCHES = {BINARY: (PING,)}


def apply(rel, data):
    for off, old, new in PATCHES[rel]:
        if data[off:off + len(old)] != old:
            raise ValueError(f"{rel} 不是 21G115 版本（{off:#x}）")
        data[off:off + len(new)] = new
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
