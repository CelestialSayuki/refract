"""iPad mini 2 Wi-Fi 版（J85AP，iPad4,4，A7/S5L8960X）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统 iOS 12.5.8（16H88），与 iPad Air（J72）同一份 IPSW、同一个系统镜像；内核文件不同（ipad4b）。
slices  原机分区：系统、数据。和 J72 一样，J85 已上机核对。

硬件标识全部取自 12.5.8（16H88）IPSW 里的 DeviceTree.j85ap：
  arm-io,s5l8960x / pmu,d2089 / multi-touch,j85 / audio-control,cs42l81 + 功放 cs35l19 / charger,k48，没有基带
  蓝牙 bluetooth,n88、Wi-Fi 经 HSIC（BCM4324，固件 vidal）。
"""

DEVICE = {
    "id": "j85",
    "name": "iPad mini 2",
    "soc": "s5l8960x",
    "kernel_chip": "s5l8960x",
    "model": "j85ap",
    "product": "iPad4,4",
    "product_id": "62a30f71d86d4474e411e47a955c17527cc1ae6a",      # 设备树 /product 的 product-id
    "cl_platform": 0x2b,            # CoreLocation 的硬件枚举：12.5.8 和 15.8.8 的 locationd 按 product-id 都认成它
    "pmu": "d2089",
    "touch": "multi-touch,j85",
    "codec": "cs42l81",
    "amp": "cs35l19",
    "charger": "k48",
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "j85",
        "build": "16H88",
        "ipsw": "iPad_64bit_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87004-062.dmg",
    },
    "slices": {"system": 1, "data": 2},
    # 覆盖 s1 前要快照下来的原机文件
    # 在 12.5.8 镜像里核对过；sep-firmware.img4 是刷机时写进去的，要上机核对
    "donor_whitelist": (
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

    # 2026-12-27 实机：设成默认进 DFU 后，原来能用的 ramdisk 启动链也起不来，没法再写回原版 LLB。原因未确认，A7 机型都禁用
    "llb_dfu_blocked": "改完后 iBEC 起不来，ramdisk 也进不去，无法写回原版 LLB",

    "ramdisk": {"version": "12.5.8", "password": "alpine", "port": 2223},
}
