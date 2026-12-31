"""iPad mini 2 蜂窝版（J86）能装的系统。键是 systems/ 下的系统名。iPadOS 做法同 Wi-Fi 版（J85），基带同 J72。"""
from ports.donors import donor
from ports.s5l8960x import ports

PORTS = {
    **ports(baseband=True, tested=()),
    # J96 iPadOS 14.8 内核 + A7 12.5.8 移植驱动 + macOS 11.6 用户态（单卷、不碰 SEP 密钥袋）
    "macos11": {
        "experimental": True,
        "default_placement": "new",
        "userland": "mac",
        "kernel_family": "ios14",
        "source_profiles": {
            "j96": donor("j96", "18H17"), "j97": donor("j97", "18H17"),
            "mac": {"build": "20G165", "rootfs_entry": "018-62224-020.dmg", "ipsw": "UniversalMac_11.6_20G165_Restore.ipsw"},
        },
        "derived": {"kernel": "j96-18H17/KernelCache", "fstab_dt": "j97-18H17/DeviceTree.jsonc",
                    "mac_kernel": "j274-20G165/kernel.raw"},
        "userland_fixups": "patches.system.macos11.rootfs.fixups",
        "macos_extras": [*(f"patches.device.s5l8960x.macos11.rootfs.{name}" for name in (
            "agx", "touch", "wifi", "gasgauge", "camera", "tablet", "bluetooth.bluetooth")), "patches.system.macos11.rootfs.setup_ramdisk"],
        "dsc_patches": [f"patches.device.s5l8960x.macos11.rootfs.{name}" for name in ("quartzcore", "skylight", "jsc")],
        "kc_sites": "patches.device.s5l8960x.macos11.kc.kc_sites",
        "patches": ["ibss.pmu_hib_flag"],
        "refract_boot_logo": False,
        "features": ["macos"],
    },
}
