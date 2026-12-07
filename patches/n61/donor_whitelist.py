"""N61（iPhone 6）需要从设备 SystemA 快照下来的 donor 白名单。"""

WHITELIST = {
    "ios15": (
        "System/Library/CoreServices/SystemVersion.plist",
        "usr/share/firmware/wifi/C-4345__s-B1",
        "usr/local/standalone/firmware/Baseband/Mav10",
        "usr/sbin/BlueTool",
        "usr/share/firmware/multitouch/N61.mtprops",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.N61.plist",
        "System/Library/Frameworks/MediaToolbox.framework/N61",
        "System/Library/PrivateFrameworks/ACTFramework.framework/N61",
        "System/Library/ProductDocuments/RegulatoryImages",
        "System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor",
        "System/Library/Watchdog/ThermalMonitor.bundle/N61AP.bundle/Info.plist",
        "Library/Audio/Tunings/N61",
        "System/Library/Caches/com.apple.factorydata",
        "usr/standalone/firmware/sep-firmware.img4",
        "usr/sbin/bluetoothd",
    ),
}


def union():
    """所有版本的并集，去重并保持首次出现的顺序。"""
    seen = []
    for paths in WHITELIST.values():
        for path in paths:
            if path not in seen:
                seen.append(path)
    return tuple(seen)


def covers(path):
    """路径是否落在白名单的某个条目下（条目本身或其子路径）。"""
    return any(path == entry or path.startswith(entry + "/") for entry in union())
