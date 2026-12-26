"""N66AP × iOS 16。J71sAP 内核、D21AP 用户态和 N66AP 原机设备树。"""

from devices.n66 import DEVICE
from patches.device.s8000.models.n66 import DRIVERS
from systems.ios16 import SYSTEM

PROFILES = {
    "n66": {**DEVICE["native"], "model": DEVICE["model"], "chip": DEVICE["chip"],
            "board": DEVICE["board"], "product": DEVICE["product"],
            "entries": {"OS": DEVICE["native"]["rootfs_entry"],
                        "KernelCache": "kernelcache.release.n66",
                        "DeviceTree": "Firmware/all_flash/DeviceTree.n66ap.im4p"}},
    "j71s": {"os_version": SYSTEM["os_version"], "build": SYSTEM["build"],
             "model": "j71sap", "chip": DEVICE["chip"], "board": 0x10,
             "ipsw": "iPad_64bit_TouchID_ASTC_16.7.16_20H392_Restore.ipsw",
             "entries": {"KernelCache": "kernelcache.release.ipad6f",
                         "OS": "087-86634-044.dmg", "Cryptex1,SystemOS": "087-86624-047.dmg"}},
    "d21": {"os_version": SYSTEM["os_version"], "build": SYSTEM["build"],
            "model": "d21ap", "chip": 0x8015, "board": 0x04,
            "ipsw": "iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw",
            "rootfs_entry": "087-86694-044.dmg",
            "entries": {"KernelCache": "kernelcache.release.iphone10",
                        "OS": "087-86694-044.dmg",
                        "Cryptex1,SystemOS": "087-86588-047.dmg",
                        "Cryptex1,AppOS": "087-86715-047.dmg"}},
}


PORTS = {
    "ios16": {
        "patch_groups": ["shared", "device/s8000", "device/n66", "device/s8000/ios16", "device/n66/ios16"],
        "workdir": "build/n66-ios16-20H392/current",
        "derived_root": "ipsw/cache/derived/n66-ios16-20H392",
        "trustcache_builder": "patches.device.s8000.ios16.impl.trustcache",
        "input_builder": "patches.device.n66.ios16.inputs",
        "hooks": "patches.device.s8000.ios16.hooks",
        "source_profiles": PROFILES,
        "derived": {"n66_dt": "n66/DeviceTree.n66ap.im4p",
                    "j71s_kernel": "j71s/kernelcache.release.ipad6f",
                    "j71s_os": "j71s/087-86634-044.dmg",
                    "j71s_cryptex_os": "j71s/087-86624-047.dmg",
                    "n66_kernel": "n66/kernelcache.release.n66",
                    "d21_kernel": "d21/kernelcache.release.iphone10",
                    "os": "d21/087-86694-044.dmg",
                    "cryptex_os": "d21/087-86588-047.dmg",
                    "cryptex_app": "d21/087-86715-047.dmg"},
        "bind_root_name": True,
        "kernel_ref": "j71s_kernel",
        "kc_report_keys": (*DRIVERS, "AppleD2255PMU"),  # 兼容旧版整驱动移植报告
        "userland": "d21",
        "bases": {"dt": "dt.base", "kc": "kc.j71s_clean"},
        "features": ["core", "pmu", "display", "charging", "touch", "wifi", "bluetooth",
                     "baseband", "audio", "vibration", "camera", "sep"],
        "patches": [],
        # N66 的 iOS 15 iBSS 不匹配 N56/J81 的休眠标志指令序列，沿用原有输入。
        # sep 只适配原机 SCRD 帧，保留 D21 原厂 mobileactivationd 和系统 UIK。
        "exclude": ["ibss.pmu_hib_flag", "rootfs.apticket", "rootfs.set_roles",
                    "rootfs.kernelcache", "rootfs.factorydata"],
        "jailbreak_modes": ["rootless"],
        "implemented_jailbreak_modes": [],
        "jailbreak_layout_features": {},
        "bootargs": "amfi_get_out_of_my_way=0x1 cs_enforcement_disable=1 wdt=-1",
        "default_placement": "new",
        "data_protection": "none",
        "data_protection_modes": ["none", "encrypted"],
    },
}
