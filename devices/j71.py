"""iPad Air Wi-Fi 版（J71AP，iPad4,1，A7/S5L8960X）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统 iOS 12.5.8（16H88），与蜂窝版（J72）同一份 IPSW、同一个系统镜像、同一份内核（ipad4），只有设备树和 SEP 固件不同。
slices  原机分区：系统、数据。照 J72 写的，没有上机核对。

硬件标识取自 12.5.8（16H88）IPSW 里的 DeviceTree.j71ap，和 DeviceTree.j72ap 逐项比过：
  少了基带（baseband、usb-ehci1/hsic-baseband、uart3），Wi-Fi 模块是 syrah（J72 是 dureza），相机 sensor-type 是 0x20（J72 是 0x21），其余相同。
  触摸写的就是 multi-touch,j72，没有 multi-touch,j71。
"""

DEVICE = {
    "id": "j71",
    "name": "iPad Air Wi-Fi",
    "soc": "s5l8960x",
    "kernel_chip": "s5l8960x",
    "model": "j71ap",
    "product": "iPad4,1",
    "product_id": "ce08cc8e83885a02c3650de2a7796daeb1cb7c5f",      # 设备树 /product 的 product-id
    "cl_platform": 0x25,            # CoreLocation 的硬件枚举（14.8 的 locationd 按 product-id 认成它）
    "pmu": "d2089",
    "touch": "multi-touch,j72",
    "codec": "cs42l81",
    "amp": "max98711",
    "charger": "k48",
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "j71",
        "build": "16H88",
        "ipsw": "iPad_64bit_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87004-062.dmg",
    },
    "slices": {"system": 1, "data": 2},
    # 覆盖 s1 前要快照下来的原机文件
    # 在 12.5.8 镜像里核对过；sep-firmware.img4 是刷机时写进去的，要上机核对
    "donor_whitelist": (
        "System/Library/CoreServices/SystemVersion.plist",
        # Wi-Fi（BCM4324，4324b5）与触摸（J72.mtprops）等固件，整目录
        "usr/share/firmware",
        "usr/sbin/BlueTool",
        "usr/sbin/bluetoothd",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.J71.plist",
        "System/Library/Frameworks/MediaToolbox.framework/J71",
        "System/Library/PrivateFrameworks/ACTFramework.framework/J71",
        "System/Library/ProductDocuments/RegulatoryImages",
        "System/Library/Watchdog/ThermalMonitor.bundle/J71AP.bundle/Info.plist",
        "Library/Audio/Tunings/J71",
        # 本机个性化的 SEP 固件（ramdisk 加载 SEP，加密 Data 与 systembag 依赖）
        "usr/standalone/firmware/sep-firmware.img4",
    ),

    # A7 都不能默认进 DFU，见 devices/j85.py
    "llb_dfu_blocked": "改完后 iBEC 起不来，ramdisk 也进不去，无法写回原版 LLB",

    "ramdisk": {"version": "12.5.8", "password": "alpine", "port": 2223},
}
