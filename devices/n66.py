"""iPhone 6s Plus（N66AP，S8000）。原机系统为 iOS 15.8.8。"""

DEVICE = {
    "id": "n66",
    "preserve_native": True,
    "name": "iPhone 6s Plus",
    "soc": "s8000",
    "model": "n66ap",
    "product": "iPhone8,2",
    "chip": 0x8000,
    "board": 0x06,
    "pmu": "d2255",
    "touch": "multi-touch,n66,2",
    "charger": "SN2400",
    "memory": {"base": 0x800000000, "size": 0x80000000},
    # 原机 15.8.8 的卷布局。s3 是 xART，基带数据在 s4。
    "slices": {"system": 1, "data": 2, "xart": 3, "baseband": 4,
               "hardware": 5, "preboot": 6, "update": 7},
    "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2223},
    "donor_whitelist": "patches.device.n66.donor_whitelist",
    "native": {
        "version": "15",
        "os_version": "15.8.8",
        "profile": "n66",
        "build": "19H422",
        "ipsw": "iPhone_5.5_15.8.8_19H422_Restore.ipsw",
        # 相对 ipsw/cache/derived，启动组件尚未验证。
        "ibss": "extracted/n66ap_ios15/iBSS.n66.patched",
        "ibec": "extracted/n66ap_ios15/iBEC.n66.dec",
        "rootfs_entry": "098-68819-067.dmg",
    },
}
