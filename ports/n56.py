"""N56 能装的系统：每个系统用哪些 donor、选哪些补丁、默认装哪些功能。

键是 systems/ 下的系统名。donor 来源（source_profiles）按设备名命名：n66 = iPhone 6s Plus，
j96 = iPad mini 4，j42d = Apple TV HD，d21 = iPhone 8 Plus；原机 n56 由 devices/n56.py 提供。
derived 的路径相对 derived_root（默认 ipsw/cache/derived）。
"""

PORTS = {
    # J96 内核 + 完整 KC 构建链
    "ios13": {
        "patch_groups": ["shared", "device/t7000", "device/n56", "device/t7000/ios13"],
        "userland": "j96",
        "ramdisk_port": 2222,
        "trustcache_builder": "patches.device.t7000.ios13.impl.rootfs.trustcache",
        "source_profiles": {
            "n66": {"build": "17H35", "rootfs_entry": "038-68134-036.dmg",
                    "ipsw": "iPhone_5.5_13.7_17H35_Restore.ipsw"},
            "j96": {"build": "17H35", "rootfs_entry": "038-68261-036.dmg",
                    "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw"},
        },
        "derived": {
            "j96_kernel": "extracted/j96ap_ios13/kernelcache.release.ipad5",
            "trustcache": "extracted/j96ap_ios13/038-68261-036.dmg.trustcache",
        },
        "donors": {
            "apfs14": "projects/dualra1n-bin/apfsios14",   # iOS14 的 fsck + apfs.fs
            "sys12_mount_hint": "disk0s1s1",
        },
        "profile_cdhashes": [
            "ea9b6b492e5f1fc2e1692a0ec93c65ab594c20c4",  # bluetoothd.xpc13
            "e001b09ea59f73cc2804d1654059138ed571029a",  # BlueTool 16H88
            "f2a9b00a2e7fb8e0fefbccdf80bfc79a2aec2202",  # nanoregistryd
            "2f4f85f4bdd0937195536da3d89927dfd01b142f",  # nanoregistrylaunchd
            "44b3dce9c846916db1419304401ceabe9b872031",  # fairplayd.H2
            "eff0e0b43afd6e72cfd81fda04325ce4282d9824",  # healthappd
        ],
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        "exclude": [],
        "features": ["pmu", "touch", "charging", "chestnut", "wifi", "vibration", "audio", "core", "ui",
                     "bluetooth", "baseband", "sep", "health", "checkra1n", "touchid"],
    },

    # J96 内核、N66 驱动
    "ios14": {
        "patch_groups": ["shared", "device/t7000", "device/n56", "device/t7000/ios14"],
        "userland": "j96",
        "workdir": "build/n56-ios14-18H17/current",
        "derived_root": "ipsw/cache/derived/ios14-18H17",
        "input_builder": "patches.device.t7000.ios14.inputs",
        "trustcache_builder": "patches.device.t7000.ios14.impl.rootfs.keybag_boot",
        "source_profiles": {
            "n66": {"build": "18H17", "rootfs_entry": "018-62019-016.dmg",
                    "ipsw": "iPhone_5.5_14.8_18H17_Restore.ipsw"},
            "j96": {"build": "18H17", "rootfs_entry": "018-61977-016.dmg",
                    "ipsw": "iPad_64bit_TouchID_14.8_18H17_Restore.ipsw"},
        },
        "derived": {"j96_kernel": "j96/KernelCache", "trustcache": "j96/StaticTrustCache"},
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": ["dt.boot_volumes"],
        "exclude": [],
        "features": ["core", "charging", "chestnut", "touch", "wifi", "bluetooth", "baseband", "vibration",
                     "pmu", "audio", "sep", "ans", "ui", "motion", "camera", "companion", "watch",
                     "checkra1n", "touchid"],
    },

    # J96 基础系统、N66 配套
    "ios15": {
        "patch_groups": ["shared", "system/ios15", "device/t7000", "device/n56", "device/t7000/ios15"],
        "userland": "j96",
        "hooks": "patches.device.t7000.ios15.hooks",
        "workdir": "build/n56-ios15-19H422/current",
        "derived_root": "ipsw/cache/derived/ios15-19H422",
        "input_builder": "patches.device.t7000.ios15.inputs",
        "trustcache_builder": "patches.device.t7000.ios15.impl.rootfs.trustcache",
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
        # rootless/rootful 互斥，由 jailbreak_mode 选
        "features": ["core", "touch", "pmu", "ans", "sep", "camera", "ui", "charging", "chestnut", "wifi",
                     "vibration", "bluetooth", "baseband", "motion", "companion", "watch", "touchid", "audio",
                     "palera1n", "ssv", "paleinfo", "rootless"],
    },

    # tvOS 16.6 J42d 内核 + iPhone 8 Plus（D21）16.7.16 用户态
    "ios16": {
        "patch_groups": ["shared", "device/t7000", "device/n56", "device/t7000/ios16"],
        "workdir": "build/n56-ios16-20H392/current",
        "derived_root": "ipsw/cache/derived/ios16-20H392",
        "input_builder": "patches.device.t7000.ios16.inputs",
        "trustcache_builder": "patches.device.t7000.ios16.impl.trustcache",
        "source_profiles": {
            # 设备树底料与 15 共用（N56 原生 + N66 文件系统节点）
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
