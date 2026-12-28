"""iPad Air 2 Wi-Fi（AP，iPad5,3，A8X/T7001）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统 iPadOS 15.8.8。s1/s2 上的就是它；iBSS/iBEC、SEP 固件与 donor 快照都从这里取。
slices  原机分区：系统、数据，以及 iOS 15 的 Hardware/Preboot/Update（Wi-Fi 机型没有基带）。Hardware 与 Update 在 s3、s5 的次序每次刷机不固定
        （用户多次刷机验证），这里的 3/5 只用来划保留分区；要用 Hardware 卷时按 role=0x140 找（Apfs.slice_by_role）。
"""

DEVICE = {
    "id": "j81",
    "name": "iPad Air 2",
    "soc": "t7001",
    "model": "j81ap",
    "product": "iPad5,3",
    "pmu": "d2207",
    "touch": "multi-touch,j82",
    "codec": "cs42l81",
    "charger": "k48",
    "memory": {"base": 0x800000000, "size": 0x80000000},

    "native": {
        "version": "15",
        "profile": "j81",
        "build": "19H422",
        "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw",
        "rootfs_entry": "098-68727-067.dmg",
    },
    "slices": {"system": 1, "data": 2, "hardware": 3, "preboot": 4, "update": 5},
    # 覆盖 s1 前要快照下来的原机文件
    "donor_whitelist": (
        "System/Library/CoreServices/SystemVersion.plist",
        # 本机个性化的 SEP 固件：覆盖 s1 后 ramdisk 加载 SEP（加密 Data、systembag）只能从快照取
        "usr/standalone/firmware/sep-firmware.img4",
        # Wi-Fi（BCM4350）、蓝牙、触控等用户态加载的固件（rootfs/finish.py 整目录拷）
        "usr/share/firmware",
        # 出厂数据：15 实际在 Hardware 卷，这里只是指过去的路径（快照为空）；收尾直接从 Hardware 卷拷
        "System/Library/Caches/com.apple.factorydata",
    ),

    # iPad Air 2 没有 12.5.x，ramdisk 用原机版本
    "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2223,
                "kernel_patch": "patches.device.t7001.macos12.kc.ramdisk_kernel"},
}
