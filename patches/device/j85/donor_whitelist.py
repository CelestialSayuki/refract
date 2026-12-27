"""需要从设备 SystemA 快照下来的 donor 白名单，规则同 device/j72/donor_whitelist；没有基带。

路径在 12.5.8（16H88）的系统镜像里核对过；sep-firmware.img4 是刷机时写进去的，镜像里没有，要上机核对。
"""

WHITELIST = {
    "ios15": (
        "System/Library/CoreServices/SystemVersion.plist",
        # Wi-Fi（BCM4324，4324b5）与触摸（J85.mtprops）等固件，整目录
        "usr/share/firmware",
        "usr/sbin/BlueTool",
        "usr/sbin/bluetoothd",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.J85.plist",
        "System/Library/Frameworks/MediaToolbox.framework/J85",
        "System/Library/PrivateFrameworks/ACTFramework.framework/J85",
        "System/Library/ProductDocuments/RegulatoryImages",
        "System/Library/Watchdog/ThermalMonitor.bundle/J85AP.bundle/Info.plist",
        "Library/Audio/Tunings/J85",
        # 本机个性化的 SEP 固件（ramdisk 加载 SEP，加密 Data 与 systembag 依赖）
        "usr/standalone/firmware/sep-firmware.img4",
    ),
}
