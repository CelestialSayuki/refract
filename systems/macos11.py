"""macOS 11.6（20G165）用户态，内核借 iPadOS 14.8（同是 Darwin 20.6）。"""

SYSTEM = {
    "version": "macos11",
    "os_version": "11.6",
    "build": "20G165",
    # 各项的来由见 systems/macos12.py；wdt=-1 同 iOS 13/14/15。
    # 不带 -v：带 -v 的几次开机都停在驱动启动阶段、停的位置每次不同（原因没查实），其他系统都不带。
    # 没有屏幕文字时看主机：内核起来后 USB 上出现设备，用户态起来后 2222 端口能连
    "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 "
                "IOUSBDeviceController-configuration=standardBringup kernelmanagerd=1 "
                "ipc_control_port_options=0 vm_compressor=4 wdt=-1",
    "root_device": "disk0s1s",
    "volumes": {
        "mode": "independent",
        "names": {"system": "SystemMac11", "data": "DataMac11"},
        "min_slice": 3,
        # 单卷可写根：不建 Data、不缝 firmlink，也不写 role（iPadOS 13 按 role 找自己的卷）
        "single_volume": True,
        "volume_group": False,
    },
    "data_protection": "none",
    "data_protection_modes": ["none"],
    "full_trustcache": True,
    "trustcache_builder": "patches.system.macos11.rootfs.trustcache",
}
