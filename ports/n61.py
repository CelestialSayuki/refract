"""N61（iPhone 6）能装的系统：donor 来源、补丁组与默认功能。"""

PORTS = {
    # J96 基础系统、N66 配套（已实机验证，供 slots 识别现有 15-1 槽位）
    "ios15": {
        "patch_groups": ["n56/shared", "n56/ios15"],
        "hooks": "patches.n56.ios15.hooks",
        "workdir": "build/n61-ios15-19H422/current",
        "derived_root": "ipsw/cache/derived/ios15-19H422",
        "input_builder": "patches.n56.ios15.inputs",
        "trustcache_builder": "patches.n56.ios15.impl.rootfs.trustcache",
        "source_profiles": {
            "n66": {"build": "19H422", "rootfs_entry": "098-68819-067.dmg",
                    "ipsw": "iPhone_5.5_15.8.8_19H422_Restore.ipsw"},
            "j96": {"build": "19H422", "rootfs_entry": "098-68727-067.dmg",
                    "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
        },
        "derived": {"j96_kernel": "j96/KernelCache", "trustcache": "j96/StaticTrustCache"},
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": ["dt.boot_volumes"],
        "exclude": [],
        "features": ["core", "touch", "pmu", "ans", "sep", "camera", "ui", "charging", "chestnut", "wifi",
                     "vibration", "bluetooth", "baseband", "motion", "companion", "watch", "touchid", "audio",
                     "palera1n", "ssv", "paleinfo", "rootless"],
    },

    # tvOS 16.6 J42d 内核 + iPhone 8 Plus（D21）16.7.16 用户态
    "ios16": {
        "patch_groups": ["n56/shared", "n56/ios16"],
        "workdir": "build/n61-ios16-20H392/current",
        "derived_root": "ipsw/cache/derived/ios16-20H392",
        "input_builder": "patches.n56.ios16.inputs",
        "trustcache_builder": "patches.n56.ios16.impl.trustcache",
        "source_profiles": {
            # 设备树底料与 15 共用（N61 原生 + N66 文件系统节点）
            "n66": {"build": "19H422", "ipsw": "iPhone_5.5_15.8.8_19H422_Restore.ipsw"},
            "j96": {"build": "19H422", "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
            "j42d": {"build": "20M73", "rootfs_entry": "096-56462-077.dmg",
                     "ipsw": "AppleTV5,3_16.6_20M73_Restore.ipsw"},
            "d21": {"build": "20H392", "ipsw": "iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw"},
        },
        "derived": {
            "j42d_kernel": "../ios16-20M73/j42d/KernelCache",
            "j42d_raw": "../ios16-20M73/j42d/kernel.raw",
            "n56_dt": "../ios15-19H422/n56/DeviceTree.jsonc",
            "n66_dt": "../ios15-19H422/n66/DeviceTree.jsonc",
        },
        "kernel_ref": "j42d_kernel",
        "bases": {"dt": "dt.base", "kc": "kc.j42d_clean"},
        "patches": [],
        "exclude": [],
        "features": ["core", "ans", "sep", "chestnut", "touch", "charging", "usb", "baseband", "wifi",
                     "audio", "vibration", "nfc", "camera", "als", "motion", "touchid", "gpu", "bluetooth",
                     "palera1n", "rootless"],
    },
}
