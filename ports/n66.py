"""iPhone 6s Plus（N66）能装的系统。

16  iPad 5（J71s，同为 A9）的内核 + iPhone 8 Plus（D21）的系统镜像；A9 的显卡、编解码插件取自 J71s 的系统镜像。见 docs/n66/16.md。
"""
from ports.donors import donor

PORTS = {
    "ios16": {
        "experimental": True,
        "default_placement": "new",
        "userland": "d21",
        "source_profiles": {"d21": donor("d21", "20H392"), "j71s": donor("j71s", "20H392")},
        "derived": {"kernel": "j71s-20H392/KernelCache"},
        # 只给 tvOS 内核、旧 SEP 或 A8 用的
        "exclude": ["ibss.pmu_hib_flag", "kc.legacy_sep", "kc.sks_rpc", "kc.sks_data", "kc.art_wait", "kc.apfs_unenc", "kc.pmu_null", "kc.usb_device",
                    "kc.lse_emul", "kc.rtbuddy_legacy", "kc.sandbox", "rootfs.activation", "rootfs.factorydata", "rootfs.keybag_own", "rootfs.motion", "rootfs.oscar"],
        "features": ["core", "wifi", "baseband"],
        "implemented_jailbreak_modes": [],              # 越狱还没移植
        "data_protection": "none",                      # 默认不加密；encrypted 也验证过
        "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 wdt=-1 wlan.dk=0",  # Wi-Fi 用内核里的驱动，不用 DriverKit 的
    },
}
