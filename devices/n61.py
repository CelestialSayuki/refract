"""iPhone 6（N61AP）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统。s1/s2 上的就是它；iBSS/iBEC、SEP 固件、开机 logo 与 donor 快照都从这里取。
slices  原机分区：系统、数据、基带。新系统不能用 data 与 baseband。

硬件标识全部取自本机 12.5.8（16H88）IPSW 里的 DeviceTree.n61ap：
  arm-io,t7000 / pmu,d2186 / multi-touch,n61 / audio-control,cs42l67 / charger,sn2400
"""

DEVICE = {
    "id": "n61",
    "name": "iPhone 6",
    "soc": "t7000",
    "model": "n61ap",
    "product": "iPhone7,2",
    "pmu": "d2186",
    "product_id": "172a43569a472d69a2e455635e5592b4c42ab4d1",      # 设备树 /product 的 product-id
    "cl_platform": 0x35,            # CoreLocation 的硬件枚举，紧跟 N56
    "touch": "multi-touch,n61",
    "touch_merge": "C1F59,1",       # 触摸 personality 的 mt-merge-personality
    "wifi_firmware": "tempranillo", # Wi-Fi B1 固件文件名前缀
    # 13 的 CommCenter：TelephonyRadiosGetProduct 对 N61AP 返回 0x1a，表按 product-0x11 索引；
    # 把第 9 项（字节 18..20）从未知机型改成已有的 Mav10 分支（没有 N61 的 IPSW，未核实）
    "commcenter_13": (18, "0102"),
    "codec": "CS42L67",
    "charger": "SN2400",
    # 法规图：型号对应的那张（A/B）、文件名后缀
    "regulatory": {"variants": {"A1549": "A", "A1586": "B", "A1589": "B"}, "suffix": "_2only_@2x~iphone.png"},
    # 热管理：12.5.8 原生 ThermalMonitor 里该机型的配置和产品类
    "thermal": {
        "config": "System/Library/Watchdog/ThermalMonitor.bundle/N61AP.bundle/Info.plist",
        "config_dest": "System/Library/ThermalMonitor/N61AP-Info.plist",
        "config_sha256": "f739e04b9cd1c832fc3c4f6af5996e61abe96b700091241f82bebb7fe972dcc2",
        "product": 0x43a35, "compare": "a94687528900a0721f01096b", "branch": "b.ne",
        "filter_words": 2,
    },
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "n61",
        "build": "16H88",
        "ipsw": "iPhone_4.7_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87263-058.dmg",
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
        "usr/share/firmware/multitouch/N61.mtprops",
        "System/Library/LaunchDaemons/com.apple.jetsamproperties.N61.plist",
        "System/Library/Frameworks/MediaToolbox.framework/N61",
        "System/Library/PrivateFrameworks/ACTFramework.framework/N61",
        "System/Library/ProductDocuments/RegulatoryImages",
        "System/Library/Watchdog/ThermalMonitor.bundle/N61AP.bundle/Info.plist",
        "Library/Audio/Tunings/N61",
        # 出厂校准数据
        "System/Library/Caches/com.apple.factorydata",
        # SEP 固件（ramdisk.SEP_FIRMWARE、finish 阶段 cp，加密 Data 与 systembag 依赖）
        "usr/standalone/firmware/sep-firmware.img4",
        # 蓝牙守护进程（bluetoothd 补丁的来源）
        "usr/sbin/bluetoothd",
    ),

    "ramdisk": {"version": "12.5.8", "password": "alpine", "port": 2224},
}
