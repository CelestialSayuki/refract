"""iPhone 6 Plus（N56AP）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统。s1/s2 上的就是它；iBSS/iBEC、SEP 固件、开机 logo 与 donor 快照都从这里取。
slices  原机分区：系统、数据、基带。新系统不能用 data 与 baseband。
"""

DEVICE = {
    "id": "n56",
    "name": "iPhone 6 Plus",
    "soc": "t7000",
    "model": "n56ap",
    "product": "iPhone7,1",
    "pmu": "d2186",
    "product_id": "21a4d740953b746cec1360a18c6ad1bcff246dd0",      # 设备树 /product 的 product-id
    "cl_platform": 0x34,            # CoreLocation 的硬件枚举
    "touch": "multi-touch,n56",
    "touch_fallback": "multi-touch,j96",
    "touch_merge": "C1F5A,1",       # 触摸 personality 的 mt-merge-personality
    "wifi_firmware": "barbera",     # Wi-Fi B1 固件文件名前缀
    "codec": "CS42L67",
    "charger": "SN2400",
    # 法规图：型号对应的那张（A/B）、文件名后缀
    "regulatory": {"variants": {"A1522": "A", "A1524": "B"}, "suffix": "_3only_@3x~iphone.png"},
    # 热管理：12.5.8 原生 ThermalMonitor 里该机型的配置和产品类
    "thermal": {
        "config": "System/Library/Watchdog/ThermalMonitor.bundle/N56AP.bundle/Info.plist",
        "config_dest": "System/Library/ThermalMonitor/N56AP-Info.plist",
        "config_sha256": "4d2bcb80cce8af4819f02656b766896aade37151d88b346c3d11df6fc0501817",
        "product": 0x427ac, "compare": "89f584528900a0721f01096b", "branch": "b.eq",
        "filter_words": 3,
    },
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "n56",
        "build": "16H88",
        "ipsw": "iPhone_5.5_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87140-057.dmg",
    },
    "slices": {"system": 1, "data": 2, "baseband": 3},
    # 覆盖 s1 前要快照下来的原机文件
    "donor_whitelist": (
        # 版本确认：覆盖前必须能读到本机版本，用于校验快照来源
        "System/Library/CoreServices/SystemVersion.plist",
        # Wi-Fi B1 固件
        "usr/share/firmware/wifi/C-4345__s-B1",
        # 基带 Mav10 固件
        "usr/local/standalone/firmware/Baseband/Mav10",
        # 蓝牙工具
        "usr/sbin/BlueTool",
        # 触摸与机型文件
        "usr/share/firmware/multitouch/N56.mtprops",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.N56.plist",
        "System/Library/Frameworks/MediaToolbox.framework/N56",
        "System/Library/PrivateFrameworks/ACTFramework.framework/N56",
        "System/Library/ProductDocuments/RegulatoryImages",
        "System/Library/Watchdog/ThermalMonitor.bundle/N56AP.bundle/Info.plist",
        "Library/Audio/Tunings/N56",
        # 出厂校准数据
        "System/Library/Caches/com.apple.factorydata",
        # SEP 固件（ramdisk.SEP_FIRMWARE、finish 阶段 cp，加密 Data 与 systembag 依赖）
        "usr/standalone/firmware/sep-firmware.img4",
        # 蓝牙守护进程（bluetoothd 补丁的来源）
        "usr/sbin/bluetoothd",
    ),

    "ramdisk": {"version": "12.5.8", "password": "alpine", "port": 2223},
}
