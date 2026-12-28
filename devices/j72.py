"""iPad Air（J72AP，iPad4,2，A7/S5L8960X）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统 iOS 12.5.8（16H88）。s1/s2 上的就是它；iBSS/iBEC、SEP 固件、开机 logo 与 donor 快照都从这里取。
slices  原机分区：系统、数据。12.5.8 没有单独的基带数据卷（实机卷表只有 s1、s2）：
        固件与 bbticket.der 在 System 的 /usr/local/standalone/firmware/Baseband/Mav7Mav8，Data 的 wireless/ 下只有日志和统计，没有 baseband_data。

硬件标识全部取自本机 12.5.8（16H88）IPSW 里的 DeviceTree.j72ap：
  arm-io,s5l8960x / pmu,d2089 / multi-touch,j72 / audio-control,cs42l81 / charger,k48 / baseband,n41（HSIC，Mav7）
  蓝牙 bluetooth,n88、Wi-Fi 经 HSIC（BCM4324 一类）。同一份 IPSW 还含 J71、J73，机型差异只在 DT 与固件文件。
"""

DEVICE = {
    "id": "j72",
    "name": "iPad Air",
    "soc": "s5l8960x",
    "kernel_chip": "s5l8960x",      # 内核版本串里的芯片名：原机 12.5.8 官方写 S5L8960X（13 的内核底子是 A8 的 T7000）
    "model": "j72ap",
    "product": "iPad4,2",
    "product_id": "c2558dbe6773c46dc78f8f7e424baf1a6699b6cf",      # 设备树 /product 的 product-id
    "cl_platform": 0x26,            # CoreLocation 的硬件枚举
    "pmu": "d2089",
    "touch": "multi-touch,j72",
    "codec": "cs42l81",
    "amp": "max98711",
    "charger": "k48",
    "baseband": "Mav7Mav8",         # 基带固件目录名
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "j72",
        "build": "16H88",
        "ipsw": "iPad_64bit_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87004-062.dmg",
    },
    "slices": {"system": 1, "data": 2},
    # 覆盖 s1 前要快照下来的原机文件
    # 实机 s1 上都在；这台没有 System/Library/Caches/com.apple.factorydata（A8 起才有）
    "donor_whitelist": (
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

    # A7 都不能默认进 DFU，见 devices/j85.py
    "llb_dfu_blocked": "改完后 iBEC 起不来，ramdisk 也进不去，无法写回原版 LLB",

    "ramdisk": {"version": "12.5.8", "password": "alpine", "port": 2223},
}
