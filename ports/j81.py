"""iPad Air 2 Wi-Fi 版（J81）能装的系统。"""
from ports.donors import donor, parts
from ports.t7001 import ports

PORTS = ports("j81") | {
    # tvOS 16.6 内核 + 15.8.8 的 A8X 驱动 + iPad 5 16.7.16 的系统。离线构建过，没上机（docs/j81/16.md）
    "ios16": {
        "experimental": True,
        "default_placement": "new",
        "userland": "j71s",
        "jetsam_base": "J71s",
        "source_profiles": {"j71s": donor("j71s", "20H392"), "j42d": parts("j42d", "20M73", "内核")},
        "derived": {"kernel": "j42d-20M73/KernelCache"},
        "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 wdt=-1",
        # 原机的 SEP、闪存固件是 15.8.8 的，不用 12 的旧协议转换和激活改法；设备树本来就全；内存 2 GB；缓存里自带 H6 相机插件
        "exclude": ["dt.platform", "kc.legacy_sep", "kc.sks_data", "kc.rtbuddy_legacy", "rootfs.activation", "rootfs.jetsam", "rootfs.camera"],
        "features": ["core", "palera1n", "rootless"],
    },

    # tvOS 17.6.1 内核 + 15.8.8 的 A8X 驱动 + iPad 6 17.7.12 的系统。离线构建过，没上机（docs/j81/17.md）
    "ios17": {
        "experimental": True,
        "default_placement": "new",
        "userland": "j71b",
        "jetsam_base": "J71b",
        "source_profiles": {"j71b": donor("j71b", "21H472"), "j42d": parts("j42d", "21M80", "内核")},
        "derived": {"kernel": "j42d-21M80/KernelCache"},
        "exclude": ["dt.platform", "kc.legacy_sep", "kc.sks_data", "kc.rtbuddy_legacy", "rootfs.activation", "rootfs.jetsam"],
        "features": ["core", "palera1n", "rootless"],
    },
}
