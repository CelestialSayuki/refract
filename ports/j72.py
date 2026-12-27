"""J72 能装的系统：每个系统用哪些 donor、选哪些补丁、默认装哪些功能。

键是 systems/ 下的系统名。donor 来源（source_profiles）按设备名命名：j96 = iPad mini 4，j97 = iPad mini 4 蜂窝版
（只取它的 /filesystems 卷表）；原机 j72 由 devices/j72.py 提供。
derived 写“机型-版本/名字”，见 core/firmware.py。
"""

PORTS = {
    # iOS 13 内核本体仍带 S5L8960X/Cyclone，只缺 A7 的 22 个 kext：KC 底子用 J96 13.7（A8，1MB L2、双核，与 A7 同），
    # A7 kext 从 12.5.8 内核移植进来（patches/device/s5l8960x/）。现在只有 base，其余功能随 kext 移植逐项加入。
    "ios13": {
        "patch_groups": ["shared", "system/ios13", "device/s5l8960x", "device/j72", "device/s5l8960x/ios13"],
        "userland": "j96",
        "ramdisk_port": 2222,
        "trustcache_builder": "patches.device.s5l8960x.ios13.impl.rootfs.trustcache",
        "source_profiles": {
            "j96": {"build": "17H35", "rootfs_entry": "038-68261-036.dmg",
                    "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw"},
            "j97": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw"},
        },
        "derived": {
            "j96_kernel": "j96-17H35/KernelCache",
            "trustcache": "j96-17H35/StaticTrustCache",
            "j97_dt": "j97-17H35/DeviceTree.jsonc",
            "native_dt": "j72-16H88/DeviceTree.jsonc",
            "j72_kernel12": "j72-16H88/kernel.raw",
        },
        "donors": {"apfs14": "projects/dualra1n-bin/apfsios14"},   # iOS 14 的 fsck + apfs.fs
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        # factorydata：这台的 12.5.8 没有这个文件。
        "exclude": ["rootfs.factorydata"],
        "features": ["core", "wifi", "bluetooth", "baseband", "checkra1n"],
    },

    # 14.8：同一套 J96 底子，A7 驱动从 12.5.8 直接搬。已上机
    "ios14": {
        "default_placement": "new",
        "patch_groups": ["shared", "system/ios14", "device/j72", "device/s5l8960x/ios14"],
        "userland": "j96",
        "ramdisk_port": 2222,
        "trustcache_builder": "patches.device.s5l8960x.ios14.impl.rootfs.trustcache",
        "source_profiles": {
            "j96": {"build": "18H17", "rootfs_entry": "018-61977-016.dmg",
                    "ipsw": "iPad_64bit_TouchID_14.8_18H17_Restore.ipsw"},
            "j97": {"build": "18H17", "ipsw": "iPad_64bit_TouchID_14.8_18H17_Restore.ipsw"},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {
            "j96_kernel": "j96-18H17/KernelCache",
            "trustcache": "j96-18H17/StaticTrustCache",
            "j97_dt": "j97-18H17/DeviceTree.jsonc",
            "native_dt": "j72-16H88/DeviceTree.jsonc",
        },
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        "exclude": ["rootfs.factorydata"],
        "features": ["core", "wifi", "bluetooth", "baseband", "checkra1n"],
    },

    # 15.8.8：路线同 14，越狱同 N56 的 15。已上机
    "ios15": {
        "default_placement": "new",
        "patch_groups": ["shared", "system/ios15", "device/j72", "device/s5l8960x/ios15"],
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
            "native_dt": "j72-16H88/DeviceTree.jsonc",
        },
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        "exclude": ["rootfs.factorydata"],
        "features": ["core", "wifi", "bluetooth", "baseband", "palera1n", "rootless"],
    },


}
