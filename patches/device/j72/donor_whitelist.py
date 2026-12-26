"""需要从设备 SystemA 快照下来的 donor 白名单（按版本分组，合并后即为快照范围）。

规则同 device/n56/donor_whitelist：只放设备独有、无法从 ipsw 重新派生的路径；覆盖 System 卷之前必须按并集完整快照，
来源缺任何一项都会拒绝覆盖，所以这里只写已在实机 s1（12.5.8 / 16H88）上核对过存在的路径。
这台没有 System/Library/Caches/com.apple.factorydata（A8 机型才有），不要照抄进来。
"""

WHITELIST = {
    "ios13": (
        # 版本确认：覆盖前必须能读到本机版本，用于校验快照来源
        "System/Library/CoreServices/SystemVersion.plist",
        # Wi-Fi（BCM4324，4324b5）与触摸（J72.mtprops）等固件，整目录
        "usr/share/firmware",
        # 蓝牙工具
        "usr/sbin/BlueTool",
        "usr/sbin/bluetoothd",
        # 机型文件（J72）
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.J72.plist",
        "System/Library/Frameworks/MediaToolbox.framework/J72",
        "System/Library/PrivateFrameworks/ACTFramework.framework/J72",
        "System/Library/ProductDocuments/RegulatoryImages",
        "System/Library/Watchdog/ThermalMonitor.bundle/J72AP.bundle/Info.plist",
        "Library/Audio/Tunings/J72",
        # 基带 Mav7Mav8 固件与本机票据（bbticket.der、个性化的 sbl1.mbn），整目录约 50 MB
        "usr/local/standalone/firmware/Baseband/Mav7Mav8",
        # 本机个性化的 SEP 固件（ramdisk 加载 SEP，加密 Data 与 systembag 依赖）
        "usr/standalone/firmware/sep-firmware.img4",
    ),
}
