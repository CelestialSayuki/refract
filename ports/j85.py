"""J85（iPad mini 2 Wi-Fi 版）能装的系统。做法与 J72 相同，见 ports/j72.py；这里没有基带。

内核  驱动代码仍从 J72 的 12.5.8 内核搬：两份内核的 178 个 kext 只差功放（MAX98711 / CS35L19）和触摸参数（C1F15 / C1F14），
            功放 15.8.8 自带，触摸参数从 J85 自己的内核取。
"""

PORTS = {
    "ios15": {
        "experimental": True,           # 只在一台 A1489 上启动过，见 docs/j85/README.md
        "default_placement": "new",
        "patch_groups": ["shared", "system/ios15", "device/j85", "device/s5l8960x/ios15"],
        "userland": "j96",
        "hooks": "patches.device.s5l8960x.ios15.hooks",
        "ramdisk_port": 2222,
        "trustcache_builder": "patches.device.s5l8960x.ios15.impl.rootfs.trustcache",
        "source_profiles": {
            "j96": {"build": "19H422", "rootfs_entry": "098-68727-067.dmg",
                    "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
            "j97": {"build": "19H422", "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {
            "j96_kernel": "j96-19H422/KernelCache",
            "trustcache": "j96-19H422/StaticTrustCache",
            "j97_dt": "j97-19H422/DeviceTree.jsonc",
            "native_dt": "j85-16H88/DeviceTree.jsonc",
        },
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        "exclude": ["rootfs.factorydata"],
        "features": ["core", "wifi", "bluetooth", "palera1n", "rootless"],
    },
}
