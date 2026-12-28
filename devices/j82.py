"""iPad Air 2 Wi-Fi + Cellular（iPad5,4，A8X/T7001）：机型自身，与装哪个系统无关。

native  与 J81 同为 iPadOS 15.8.8（19H422）。内核、iBSS/iBEC 和系统镜像是同一份；
        只有 DeviceTree 和 SEP 固件按 j82ap 区分。
slices  实机 iPadOS 15.8.8：System s1、Data s2、Baseband Data s3、Hardware s4、
        Preboot s5、Update s6。基带卷永不分配、不格式化（slots identify 仍按 role 0x80 核对）。
"""

DEVICE = {
    "id": "j82",
    "name": "iPad Air 2",
    "soc": "t7001",
    "model": "j82ap",
    "product": "iPad5,4",
    "pmu": "d2207",
    "touch": "multi-touch,j82",
    "codec": "cs42l81",
    "charger": "k48",
    "baseband": "Mav10",
    "memory": {"base": 0x800000000, "size": 0x80000000},

    "native": {
        "version": "15",
        "profile": "j82",
        "build": "19H422",
        "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw",
        "rootfs_entry": "098-68727-067.dmg",
    },
    "slices": {"system": 1, "data": 2, "baseband": 3, "hardware": 4, "preboot": 5, "update": 6},
    "donor_whitelist": (
        "System/Library/CoreServices/SystemVersion.plist",
        # 本机个性化的 SEP 固件：ramdisk 加载 SEP（加密 Data、systembag）只能从快照取
        "usr/standalone/firmware/sep-firmware.img4",
        # Wi-Fi（BCM4350）、蓝牙、触控等用户态加载的固件
        "usr/share/firmware",
        # 出厂数据：装在 Hardware 卷，收尾从那里拷（s1 上的路径只是指过去）
        "System/Library/Caches/com.apple.factorydata",
    ),

    # 与 J81 同为 iPadOS 15.8.8；ramdisk 内核补丁走 T7001 的 macOS 移植
    "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2223,
                "kernel_patch": "patches.device.t7001.macos12.kc.ramdisk_kernel"},
}
