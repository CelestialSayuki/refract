"""iPhone 6s Plus（N66AP，三星 A9 S8000）：机型自身，与装哪个系统无关。台积电 A9 的 N66m 芯片编号不同，不支持。

原机 15.8.8 有自己的 xART（s3，SEP 要用）和 Preboot（s6，里面有本机签过名的 SEP 固件和票据）。
"""

DEVICE = {
    "id": "n66",
    "name": "iPhone 6s Plus",
    "soc": "s8000",
    "model": "n66ap",
    "product": "iPhone8,2",
    "pmu": "d2255",
    "touch": "multi-touch,n66",
    "wifi_firmware": "C-4350__s-C",  # 固件目录前缀：C2、C5 两种芯片版本
    "baseband": "Mav13",
    "codec": "CS42L71",
    "charger": "SN2400",
    # 法规图：型号对应的那张（A～D）、文件名后缀（浅色、深色）
    "regulatory": {"variants": {"A1634": "A", "A1687": "B", "A1699": "C", "A1690": "D"},
                   "suffixes": ("_3only_@3x~iphone.png", "_dark_3only_@3x~iphone.png")},
    "memory": {"base": 0x800000000, "size": 0x80000000},
    "ticket_in_preboot": True,
    "llb_dfu_blocked": "A9 的 LLB 不走 A7、A8 那种存储接口，现在的工具还读写不了",

    "native": {
        "version": "15",
        "profile": "n66",
        "build": "19H422",
        "ipsw": "iPhone_5.5_15.8.8_19H422_Restore.ipsw",
        "rootfs_entry": "098-68819-067.dmg",
    },
    "slices": {"system": 1, "data": 2, "xart": 3, "baseband": 4, "hardware": 5, "preboot": 6, "update": 7},
    # 覆盖 s1 前要快照下来的原机文件；机型文件取自原机 IPSW，不用快照
    "donor_whitelist": (
        "System/Library/CoreServices/SystemVersion.plist",
        # SEP 固件，原机的 System 上没有就从 Preboot 取
        "usr/standalone/firmware/sep-firmware.img4",
    ),

    "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2223},
}
