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
        # 相对 ipsw/cache/derived；首次需 DFU 解密
        "ibss": "extracted/j81ap_ios15/iBSS.j81.patched",
        "ibec": "extracted/j81ap_ios15/iBEC.j81.dec",
    },
    "slices": {"system": 1, "data": 2, "hardware": 3, "preboot": 4, "update": 5},
    "donor_whitelist": "patches.device.j81.donor_whitelist",

    # iPad Air 2 没有 12.5.x，ramdisk 用原机版本
    "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2223,
                "kernel_patch": "patches.device.t7001.macos12.kc.ramdisk_kernel"},
}
