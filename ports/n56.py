"""N56 能装的系统：每个系统用哪些 donor、选哪些补丁、默认装哪些功能。

键是 systems/ 下的系统名。donor 来源（source_profiles）按设备名命名：n66 = iPhone 6s Plus，
j96 = iPad mini 4，j42d = Apple TV HD，d21 = iPhone 8 Plus；原机 n56 由 devices/n56.py 提供。
derived 写“机型-版本/名字”，见 core/firmware.py。
"""

PORTS = {
    # J96 内核 + 完整 KC 构建链
    "ios13": {
        "experimental": True,
        "patch_groups": ["shared", "system/ios13", "device/t7000", "device/n56", "device/t7000/ios13"],
        "userland": "n66",
        "ramdisk_port": 2222,
        "trustcache_builder": "patches.device.t7000.ios13.impl.rootfs.trustcache",
        "source_profiles": {
            "n66": {"build": "17H35", "rootfs_entry": "038-68134-036.dmg",
                    "ipsw": "iPhone_5.5_13.7_17H35_Restore.ipsw"},
            "j96": {"build": "17H35", "rootfs_entry": "038-68261-036.dmg",
                    "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw"},
        },
        "derived": {
            "j96_kernel": "j96-17H35/KernelCache",
            "trustcache": "n66-17H35/StaticTrustCache",
        },
        "donors": {
            "apfs14": "projects/dualra1n-bin/apfsios14",   # iOS14 的 fsck + apfs.fs
            "sys12_mount_hint": "disk0s1s1",
        },
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        "exclude": [],
        "features": ["core", "wifi", "bluetooth", "baseband", "checkra1n"],
    },

    # J96 内核、N66 系统镜像
    "ios14": {
        "experimental": True,
        "default_placement": "new",     # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
        "patch_groups": ["shared", "system/ios14", "device/t7000", "device/n56", "device/t7000/ios14"],
        "userland": "n66",
        "workdir": "build/n56-ios14-18H17/current",
        "trustcache_builder": "patches.device.t7000.ios14.impl.rootfs.trustcache",
        "source_profiles": {
            "n66": {"build": "18H17", "rootfs_entry": "018-62019-016.dmg",
                    "ipsw": "iPhone_5.5_14.8_18H17_Restore.ipsw"},
            "j96": {"build": "18H17", "rootfs_entry": "018-61977-016.dmg",
                    "ipsw": "iPad_64bit_TouchID_14.8_18H17_Restore.ipsw"},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {"j96_kernel": "j96-18H17/KernelCache", "trustcache": "n66-18H17/StaticTrustCache"},
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": ["dt.boot_volumes"],
        "exclude": [],
        "features": ["core", "wifi", "bluetooth", "baseband", "checkra1n"],
    },

    # J96 内核、N66 系统镜像
    "ios15": {
        "experimental": True,
        "default_placement": "new",     # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
        "patch_groups": ["shared", "system/ios15", "device/t7000", "device/n56", "device/t7000/ios15"],
        "userland": "n66",
        "hooks": "patches.device.t7000.ios15.hooks",
        "workdir": "build/n56-ios15-19H422/current",
        "trustcache_builder": "patches.device.t7000.ios15.impl.rootfs.trustcache",
        "source_profiles": {
            "n66": {"build": "19H422", "rootfs_entry": "098-68819-067.dmg",
                    "ipsw": "iPhone_5.5_15.8.8_19H422_Restore.ipsw"},
            "j96": {"build": "19H422", "rootfs_entry": "098-68727-067.dmg",
                    "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {"j96_kernel": "j96-19H422/KernelCache", "trustcache": "n66-19H422/StaticTrustCache"},
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": ["dt.boot_volumes"],
        "exclude": [],
        # rootless/rootful 互斥，由 jailbreak_mode 选
        "features": ["core", "wifi", "bluetooth", "baseband", "palera1n", "rootless"],
    },

    # tvOS 16.6 J42d 内核 + iPhone 8 Plus（D21）16.7.16 用户态
    "ios16": {
        "experimental": True,
        "default_placement": "new",     # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
        "patch_groups": ["shared", "system/ios16", "device/t7000", "device/n56", "device/t7000/ios16"],
        "workdir": "build/n56-ios16-20H392/current",
        "trustcache_builder": "patches.system.ios16.impl.trustcache",
        "userland_profile": "d21",
        "source_profiles": {
            "j96": {"build": "19H422", "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw", "rootfs_entry": "098-68727-067.dmg"},
            "j42d": {"build": "20M73", "rootfs_entry": "096-56462-077.dmg",
                     "ipsw": "AppleTV5,3_16.6_20M73_Restore.ipsw"},
            "d21": {"build": "20H392", "ipsw": "iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw",
                    "images": {"os": "087-86694-044.dmg", "cryptex_os": "087-86588-047.dmg", "cryptex_app": "087-86715-047.dmg"}},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {
            "j42d_kernel": "j42d-20M73/KernelCache",
            "j42d_raw": "j42d-20M73/kernel.raw",
            "j97_dt": "j97-19H422/DeviceTree.jsonc",
        },
        "kernel_ref": "j42d_kernel",
        "bases": {"dt": "dt.base", "kc": "kc.j42d_clean"},
        "patches": [],
        "exclude": [],
        "features": ["core", "wifi", "bluetooth", "baseband", "palera1n", "rootless"],
    },
}
