"""N61 能装的系统：每个系统用哪些 donor、选哪些补丁、默认装哪些功能。

donor 来源（source_profiles）按设备名命名：j96 = iPad mini 4，
j42d = Apple TV HD（A8，tvOS 16.6 内核），d21 = iPhone 8 Plus（用户态、沙盒 profile）。
n71 = iPhone 6s（4.7"，与 iPhone 6 同为 @2x）：13～15 的系统镜像取它。

device/t7000 是 A8 通用组（N56 与 N61 共用），device/n61 放 N61 自己的差异，排在最后；同名补丁 id 以后加载的组为准。
"""

PORTS = {
    # J96 13.7 内核、N71 系统镜像。实验性：无 N61/N71 IPSW，未构建、未上机
    "ios13": {
        "experimental": True,           # 未构建、未上机；见 patches/device/n61/experimental.py
        "patch_groups": ["shared", "system/ios13", "device/t7000", "device/t7000/ios13", "device/n61"],
        "userland": "n71",
        "ramdisk_port": 2222,
        "workdir": "build/n61-ios13-17H35/current",
        "trustcache_builder": "patches.device.t7000.ios13.impl.rootfs.trustcache",
        "b1_alias_barbera": True,       # 13 的内核按 barbera 名查 B1 固件，N61 板上是 tempranillo
        "source_profiles": {
            "n71": {"build": "17H35", "rootfs_entry": "038-69187-036.dmg",
                    "ipsw": "iPhone_4.7_13.7_17H35_Restore.ipsw"},
            "j96": {"build": "17H35", "rootfs_entry": "038-68261-036.dmg",
                    "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw"},
        },
        "derived": {
            "j96_kernel": "j96-17H35/KernelCache",
            "trustcache": "n71-17H35/StaticTrustCache",
        },
        "donors": {
            "apfs14": "projects/dualra1n-bin/apfsios14",
            "sys12_mount_hint": "disk0s1s1",
        },
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": [],
        "exclude": ["kc.touchid"],      # 还没给 N61 做；音频驱动也没有，见 device/t7000/impl/kc/native.py
        "features": ["core", "wifi", "bluetooth", "baseband", "checkra1n"],
    },

    # J96 14.8 内核、N71 系统镜像。实验性：未构建、未上机
    "ios14": {
        "default_placement": "new",     # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
        "experimental": True,           # 未构建、未上机；见 patches/device/n61/experimental.py
        "patch_groups": ["shared", "system/ios14", "device/t7000", "device/t7000/ios14", "device/n61"],
        "userland": "n71",
        "workdir": "build/n61-ios14-18H17/current",
        "trustcache_builder": "patches.device.t7000.ios14.impl.rootfs.trustcache",
        "source_profiles": {
            "n71": {"build": "18H17", "device_class": "n71ap",
                    "ipsw": "iPhone_4.7_14.8_18H17_Restore.ipsw"},
            "j96": {"build": "18H17", "rootfs_entry": "018-61977-016.dmg",
                    "ipsw": "iPad_64bit_TouchID_14.8_18H17_Restore.ipsw"},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {"j96_kernel": "j96-18H17/KernelCache", "trustcache": "n71-18H17/StaticTrustCache"},
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": ["dt.boot_volumes"],
        "exclude": ["kc.touchid", "rootfs.camera_config", "rootfs.motion_platform"],      # 还没给 N61 做
        "features": ["core", "wifi", "baseband", "checkra1n"],
    },

    # J96 15.8.8 内核、N71 系统镜像；与 N56 的 15 同一套补丁，机型差异由补丁按设备清单自取
    "ios15": {
        "default_placement": "new",     # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
        "experimental": True,           # 未构建、未上机；见 patches/device/n61/experimental.py
        "patch_groups": ["shared", "system/ios15", "device/t7000", "device/t7000/ios15", "device/n61"],
        "userland": "n71",
        "hooks": "patches.device.t7000.ios15.hooks",
        "workdir": "build/n61-ios15-19H422/current",
        "trustcache_builder": "patches.device.t7000.ios15.impl.rootfs.trustcache",
        "source_profiles": {
            "n71": {"build": "19H422", "device_class": "n71ap",
                    "ipsw": "iPhone_4.7_15.8.8_19H422_Restore.ipsw"},
            "j96": {"build": "19H422", "rootfs_entry": "098-68727-067.dmg",
                    "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
            "j96_13": {"build": "17H35", "ipsw": "iPad_64bit_TouchID_13.7_17H35_Restore.ipsw", "parts": "内核"},
        },
        "derived": {"j96_kernel": "j96-19H422/KernelCache", "trustcache": "n71-19H422/StaticTrustCache"},
        "bases": {"dt": "dt.base", "kc": "kc.j96_clean"},
        "patches": ["dt.boot_volumes"],
        "exclude": [],
        "features": ["core", "wifi", "bluetooth", "baseband", "palera1n", "rootless"],
    },

    # tvOS 16.6 J42d 内核 + D21 驱动移植 + D20（iPhone 8）16.7.16 用户态
    "ios16": {
        "experimental": True,
        "default_placement": "new",     # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
        "patch_groups": ["shared", "system/ios16", "device/t7000", "device/t7000/ios16", "device/n61", "device/n61/ios16"],
        "workdir": "build/n61-ios16-20H392/current",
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
        # 机型值已落实：thermal（类名 tmc29ddb… / 产品 0x43a35 / b.ne / 2 个滤波字）、
        # AVGestalt（_devices 名字换 N61）、Wi-Fi（tempranillo）、触控、蓝牙、输入。
        # 仍待定（这些模块的 READY_MODELS 还不含 N61，dyld cache 阶段会跳过并告警）：
        #   telephony：product 枚举（N56 是 0x11）、DIAG HSIC 位置（N56 是 0x4100000）
        #   motion：provider/caps 表项与硬件枚举（N56 是 0x34）
        #   camera/avgestalt 能力位：iPhone 6 无 OIS，需按 N61 原生表核
        "features": ["core", "wifi", "bluetooth", "baseband", "palera1n", "rootless"],
    },
}
